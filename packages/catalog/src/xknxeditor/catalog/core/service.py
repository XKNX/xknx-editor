"""High-level facade that owns the engine/store and wraps every core operation."""

from __future__ import annotations

import logging
import os
import sqlite3
import stat
import threading
import time
from collections.abc import Callable, Collection, Sequence
from contextlib import suppress
from dataclasses import dataclass
from functools import wraps
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import TYPE_CHECKING, Concatenate
from weakref import WeakSet

from sqlalchemy import exists, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.pool import QueuePool

from xknxeditor.catalog.core.applications import (
    ApplicationSummary,
    get_application_detail,
    get_application_detail_by_id,
    get_application_facts,
    get_application_source,
    get_application_xml,
    get_ip_config,
    get_replaces_versions,
    get_second_application_detail,
    list_applications,
    load_application,
)
from xknxeditor.catalog.core.archive_versions import archive_versions
from xknxeditor.catalog.core.catalog_sections import (
    CatalogSectionNode,
    build_catalog_tree,
    collect_section_ids,
    list_catalog_sections,
)
from xknxeditor.catalog.core.delete import (
    ProductDeletion,
    delete_product,
    plan_product_deletion,
)
from xknxeditor.catalog.core.hardware import (
    FactoryData,
    HardwareFilters,
    ProgramSummary,
    get_factory_image,
    get_hardware,
    get_hardware_program,
    get_product_source,
    get_product_text,
    get_program_application_id,
    get_program_source,
    is_program_without_application,
    list_hardware,
    list_hardware_programs,
)
from xknxeditor.catalog.core.manufacturers import get_manufacturer, list_manufacturers
from xknxeditor.catalog.core.product_members import NoCatalogError, product_members
from xknxeditor.catalog.core.products import (
    KnownVersions,
    ProductFacts,
    ProductSummary,
    find_products_for_application,
    imported_versions,
    known_versions,
    list_products,
    product_facts,
    products_for_versions,
)
from xknxeditor.catalog.core.project_products import DifferingProgram
from xknxeditor.catalog.core.stored_files import is_project_file
from xknxeditor.catalog.core.upload import (
    StoreTidying,
    finish_taking_in,
    parse_ahead,
    referenced_files,
    tidy_store,
    upload_knxprod,
)
from xknxeditor.catalog.damage import (
    REPLACEMENT_PREFIX,
    CatalogUnusableError,
    DamagedCatalog,
    is_damaged,
    publish,
    put_aside,
    report_damaged,
    tells_damage,
    tells_replaced,
    unusable_detail,
)
from xknxeditor.catalog.db import (
    STORE_NOT_TAKEN_IN,
    create_schema,
    knxprod_dir_for,
    mark_stored_files,
    open_engine,
    url_for,
)
from xknxeditor.catalog.models import (
    CatalogMarker,
    CatalogSection,
    Hardware,
    HardwareProduct,
    HardwareProgram,
    Manufacturer,
)
from xknxeditor.prod import Application
from xknxeditor.prod.errors import ArchiveError, ImportCancelled, check_cancelled

if TYPE_CHECKING:
    from xknxeditor.prod.loader import ParsedMembers
    from xknxeditor.prod.registry import ApplicationFacts


logger = logging.getLogger(__name__)

# The services of this process: a damaged database is renamed only when none has it open.
_services: WeakSet[CatalogService] = WeakSet()
_mending = threading.RLock()
# How often the database of each path was replaced.
_replaced: dict[Path, int] = {}


def _replace(path: Path) -> None:
    """Build the schema under a different name. A reader still opening the old
    file (even in another process) must not see the new schema's journal."""
    original = path.stat()
    with NamedTemporaryFile(
        dir=path.parent, prefix=REPLACEMENT_PREFIX, suffix=".tmp", delete=False
    ) as temp:
        temporary = Path(temp.name)
    try:
        engine = open_engine(url_for(temporary))
        try:
            create_schema(engine)
            if os.name != "nt":
                temporary.chmod(stat.S_IMODE(original.st_mode))
            # Another editor may have replaced the file while we made the schema.
            if not os.path.samestat(original, path.stat()):
                return
            kept = put_aside(path)
            _replaced[path] = _replaced.get(path, 0) + 1
            logger.info("damaged catalog put aside as %s", kept)
            report_damaged(DamagedCatalog(path, kept))
            # The first import may have committed between schema creation and rename.
            with engine.begin() as connection:
                mark_stored_files(connection)
        finally:
            engine.dispose()
        publish(temporary, path)
    finally:
        # A file still locked on Windows is picked up by tidy_store later.
        for file in (temporary, temporary.with_name(temporary.name + "-journal")):
            with suppress(OSError):
                file.unlink()


def _survives_damage[**P, T](
    method: Callable[Concatenate[CatalogService, P], T],
) -> Callable[Concatenate[CatalogService, P], T]:
    """Run ``method`` again on a new database when it finds the present one damaged, so nobody
    gets a database error for it (see :meth:`CatalogService.mend`). That the catalog cannot be used
    now is raised as :class:`CatalogUnusableError`."""

    @wraps(method)
    def call(self: CatalogService, *args: P.args, **kwargs: P.kwargs) -> T:
        found_before = False
        for last in (False, False, True):
            # Do not start a new operation while the file is being replaced.
            with _mending:
                replaced = self.times_replaced
            try:
                return method(self, *args, **kwargs)
            except (SQLAlchemyError, sqlite3.Error) as exc:
                damaged = tells_damage(exc)
                if last or not (damaged or tells_replaced(exc)):
                    if (unusable := self.unusable(exc)) is not None:
                        raise unusable from exc
                    raise
            # Found again although the whole file seemed in order: it is damaged all the same.
            self.mend(
                unless_replaced_since=replaced if damaged and found_before else None
            )
            found_before = damaged
        raise AssertionError("the last try returns or raises")

    return call


@dataclass(frozen=True)
class StoreTakenIn:
    """What :meth:`CatalogService.take_in_store` did: the files taken over, and those it could
    not take over."""

    taken: int = 0
    failed: int = 0


def _by_age(store: Path) -> list[Path]:
    """The product files of ``store``, the oldest first."""
    aged: list[tuple[float, str]] = []
    for file in store.glob("*.knxprod"):
        try:
            aged.append((file.stat().st_mtime, file.name))
        except OSError:
            aged.append((0.0, file.name))
    return [store / name for _age, name in sorted(aged)]


class CatalogService:
    """Database-owning facade: one session per method call, no manual engine threading."""

    def __init__(
        self, db_path: str | Path, parse_cache_dir: Path | None = None
    ) -> None:
        db_path = Path(db_path)
        self._db_path = db_path.absolute()
        self._engine = open_engine(url_for(db_path))
        # The text of a CatalogUnusableError for the user, None for the error's own.
        self.unusable_text: Callable[[CatalogUnusableError], str] | None = None
        with _mending:
            _services.add(self)
        try:
            self._knxprod_dir = knxprod_dir_for(db_path)
            self._create_schema()
        except BaseException:
            self._engine.dispose()
            raise
        # One import at a time: two threads would both add what they have in common.
        self._import_lock = threading.Lock()
        # Content-addressed cache for parsed application IR (see product.parse_cache): where the
        # app keeps its caches, else next to the .knxprod store it belongs to.
        self._parse_cache_dir = parse_cache_dir or self._knxprod_dir.parent / "ir_cache"

    @property
    def path(self) -> Path:
        """The database file."""
        return self._db_path

    def close(self) -> None:
        """Release the database file (its pooled connections); later calls reconnect."""
        self._engine.dispose()

    @_survives_damage
    def _create_schema(self) -> None:
        create_schema(self._engine)

    # --- damage -----------------------------------------------------------

    @property
    def times_replaced(self) -> int:
        """How often this process has put a damaged database of this path aside."""
        return _replaced.get(self._db_path, 0)

    def unusable(self, error: BaseException) -> CatalogUnusableError | None:
        """``error`` as one the user understands when it tells that the catalog cannot be used
        now; None for any other."""
        if isinstance(error, CatalogUnusableError):
            return error
        detail = unusable_detail(error)
        if detail is None:
            return None
        unusable = CatalogUnusableError(self._db_path, detail)
        if self.unusable_text is not None:
            unusable.args = (self.unusable_text(unusable),)
        return unusable

    def _close_connections(self) -> None:
        """Let old readers finish before they can mistake a later write's journal
        for their own. Never wait indefinitely for a caller that may depend on us."""
        services = [s for s in _services if s.path == self.path]
        pools = [s._engine.pool for s in services]
        deadline = time.monotonic() + 0.1
        while any(isinstance(p, QueuePool) and p.checkedout() for p in pools):
            if time.monotonic() >= deadline:
                break
            time.sleep(0.001)
        for service in services:
            # Windows renames no file that is open.
            service.close()

    def mend(self, *, unless_replaced_since: int | None = None) -> None:
        """Open the database again; a damaged one is put aside first, and a new one made. What was
        put aside is told by :func:`~xknxeditor.catalog.damage.take_damaged`.

        With ``unless_replaced_since`` (a :attr:`times_replaced`) it is known to be damaged, unless
        it was replaced since; without, all of it is read to find out. Raises
        :class:`CatalogUnusableError`, and leaves the file, when it cannot be used or renamed."""
        with _mending:
            self._close_connections()
            try:
                if (
                    is_damaged(self._db_path)
                    if unless_replaced_since is None
                    else unless_replaced_since == self.times_replaced
                ):
                    # Another editor can have moved the file out of the way.
                    with suppress(FileNotFoundError):
                        _replace(self._db_path)
                create_schema(self._engine)
            except (OSError, SQLAlchemyError, sqlite3.Error) as exc:
                if (unusable := self.unusable(exc)) is not None:
                    raise unusable from exc
                raise

    @property
    @_survives_damage
    def store_taken_in(self) -> bool:
        """Whether the catalog has the products of the files that were stored when it was made
        (see :meth:`take_in_store`)."""
        with Session(self._engine) as db:
            return db.get(CatalogMarker, STORE_NOT_TAKEN_IN) is None

    @_survives_damage
    def _refers_to(self, name: str) -> bool:
        with Session(self._engine) as db:
            return name in referenced_files(db)

    @_survives_damage
    def _finish_taking_in(
        self, taken: Collection[str], not_taken: Collection[str], replaced: int
    ) -> None:
        """Note that the files are taken over, unless this is another new catalog by now, which
        lacks those named ``taken`` again."""
        with Session(self._engine) as db:
            if replaced == self.times_replaced and referenced_files(db).issuperset(
                taken
            ):
                finish_taking_in(db, not_taken)

    def take_in_store(
        self,
        *,
        cancel: threading.Event | None = None,
        taken_in: Callable[[], None] | None = None,
    ) -> StoreTakenIn:
        """Fill a new catalog from the stored product files, on any thread; ``taken_in`` is called
        after each. Stopped with ``cancel`` (:class:`~xknxeditor.prod.errors.ImportCancelled`) or
        by the end of the program, it goes on where it was with the next call. A file whose
        products cannot be read is counted and kept; one that cannot be read or stored just now is
        counted and tried again by a later call."""
        if self.store_taken_in:
            return StoreTakenIn()
        replaced = self.times_replaced
        taken = failed = 0
        referred: list[str] = []
        not_taken: list[str] = []
        # In the order they came in: of two files with the same program, the first one counts.
        for file in _by_age(self._knxprod_dir):
            check_cancelled(cancel)
            if self._refers_to(file.name):
                referred.append(file.name)
                continue
            try:
                self._take_in(file, cancel)
            except ImportCancelled:
                raise
            except FileNotFoundError:
                continue  # its product was deleted meanwhile
            except (OSError, SQLAlchemyError) as exc:
                logger.info("stored file not taken in yet: %s: %s", file.name, exc)
                failed += 1
                continue
            except Exception as exc:  # a broken archive raises errors of many kinds
                logger.info("stored file not taken in: %s: %s", file.name, exc)
                not_taken.append(file.name)
                continue
            taken += 1
            if self._refers_to(file.name):
                referred.append(file.name)
            if taken_in is not None:
                taken_in()
        if not failed:
            self._finish_taking_in(referred, not_taken, replaced)
        return StoreTakenIn(taken, failed + len(not_taken))

    def _take_in(self, file: Path, cancel: threading.Event | None) -> None:
        content = file.read_bytes()
        if not is_project_file(file):
            try:
                self.import_knxprod(content, cancel=cancel)
                return
            except ArchiveError:
                pass  # The product data of a project, which lacks Catalog.xml.
        self.import_knxprod(content, require_catalog=False, cancel=cancel)

    # --- ingest -----------------------------------------------------------

    @_survives_damage
    def import_knxprod(
        self,
        content: bytes,
        *,
        require_catalog: bool = True,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
        parsed: ParsedMembers | None = None,
        unreadable: Callable[[str], None] | None = None,
    ) -> Path:
        """Store and ingest .knxprod bytes (content-hash dedup). Returns the stored path.

        ``require_catalog=False`` ingests ``.knxproj``-embedded product data that omits
        ``Catalog.xml`` (hardware/applications still resolve devices). Setting ``cancel`` stops the
        import before it stores anything (:class:`~xknxeditor.prod.errors.ImportCancelled`);
        ``progress`` hears the application programs parsed, out of how many, ``parsed_share``
        the share (0 to 1) of their XML parsed. ``parsed`` is what :meth:`parse_ahead` returned
        for the same content. An application program of a ``.knxproj`` that cannot be read is left
        out, and ``unreadable`` hears the hardware programs missing for it; one of a ``.knxprod``
        ends the import."""
        with self._import_lock:
            return upload_knxprod(
                content,
                self._knxprod_dir,
                self._engine,
                require_catalog=require_catalog,
                cache_dir=self._parse_cache_dir,
                cancel=cancel,
                progress=progress,
                parsed_share=parsed_share,
                parsed=parsed,
                unreadable=unreadable,
            )

    @_survives_damage
    def parse_ahead(
        self,
        content: bytes,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
    ) -> ParsedMembers:
        """Parse the application programs of a ``.knxproj``'s product data that the catalog lacks,
        in helper processes, for :meth:`import_knxprod` to store them later (any thread). Changes
        only the parse cache; the other arguments are those of :meth:`import_knxprod`."""
        return parse_ahead(
            content,
            self._knxprod_dir,
            self._engine,
            self._parse_cache_dir,
            cancel=cancel,
            progress=progress,
            parsed_share=parsed_share,
        )

    @_survives_damage
    def tidy_store(self, now: float | None = None) -> StoreTidying:
        """Rewrite stored archives that still hold a project (once per catalog) and remove store
        files nothing refers to that are older than an hour (see
        :func:`~xknxeditor.catalog.core.upload.tidy_store`)."""
        return tidy_store(self._engine, self._knxprod_dir, now)

    @_survives_damage
    def delete_product(
        self,
        product_ref_id: str,
        hardware_program_id: str | None = None,
        *,
        needed: Collection[str] = (),
    ) -> ProductDeletion | None:
        """Delete a product, or only its ``hardware_program_id`` version, and garbage-collect
        what it leaves unreferenced, including its ``.knxprod`` archives and parse-cache entries.
        A program that came with a project stays while it or its application program is among
        ``needed``. ``None`` when the product is unknown."""
        return delete_product(
            self._engine,
            product_ref_id,
            hardware_program_id,
            needed=needed,
            cache_dir=self._parse_cache_dir,
        )

    @_survives_damage
    def plan_product_deletion(
        self,
        product_ref_id: str,
        hardware_program_id: str | None = None,
        *,
        needed: Collection[str] = (),
    ) -> ProductDeletion | None:
        """What :meth:`delete_product` would remove, without changing anything."""
        return plan_product_deletion(
            self._engine, product_ref_id, hardware_program_id, needed=needed
        )

    # --- manufacturers ----------------------------------------------------

    @_survives_damage
    def list_manufacturers(self) -> Sequence[Manufacturer]:
        with Session(self._engine) as db:
            return list_manufacturers(db)

    @_survives_damage
    def get_manufacturer(self, manufacturer_id: str) -> Manufacturer | None:
        with Session(self._engine) as db:
            return get_manufacturer(db, manufacturer_id)

    @_survives_damage
    def manufacturer_catalog_status(self, manufacturer_id: str) -> tuple[bool, int]:
        """Diagnostics for a failed device resolution: ``(manufacturer present, hardware-program
        count)`` for ``manufacturer_id`` (e.g. ``M-0001``). Distinguishes 'product data never
        ingested' from 'ingested, but no program id matches the device'."""
        with Session(self._engine) as db:
            present = get_manufacturer(db, manufacturer_id) is not None
            count = (
                db.scalar(
                    select(func.count())
                    .select_from(HardwareProgram)
                    .join(Hardware, HardwareProgram.hardware_id == Hardware.id)
                    .where(Hardware.manufacturer_id == manufacturer_id)
                )
                or 0
            )
        return present, count

    # --- hardware ---------------------------------------------------------

    @_survives_damage
    def list_hardware(
        self, filters: HardwareFilters | None = None
    ) -> Sequence[Hardware]:
        with Session(self._engine) as db:
            return list_hardware(db, filters)

    @_survives_damage
    def get_hardware(self, hardware_id: str) -> Hardware | None:
        with Session(self._engine) as db:
            return get_hardware(db, hardware_id)

    @_survives_damage
    def get_hardware_program(
        self, hardware_id: str, program_id: str
    ) -> HardwareProgram | None:
        with Session(self._engine) as db:
            return get_hardware_program(db, hardware_id, program_id)

    @_survives_damage
    def coupler_capabilities(self, program_id: str) -> set[str]:
        """The coupler capabilities of a hardware program (e.g. ``SecurityProxy``)."""
        from xknxeditor.catalog.models import HardwareProgramCouplerCapability

        with Session(self._engine) as db:
            return {
                row.capability
                for row in db.query(HardwareProgramCouplerCapability).filter(
                    HardwareProgramCouplerCapability.hardware_program_id == program_id
                )
            }

    @_survives_damage
    def program_media(self, program_id: str) -> tuple[set[str], bool] | None:
        """The media a hardware program supports (``MT-0`` …), and whether it is a coupler (its
        hardware is one, or it has coupler capabilities); None for a program the catalog lacks."""
        from xknxeditor.catalog.models import HardwareProgram

        with Session(self._engine) as db:
            program = db.get(HardwareProgram, program_id)
            if program is None:
                return None
            media = {row.medium_type for row in program.medium_types}
            coupler = bool(program.hardware.is_coupler)
        return media, coupler or bool(self.coupler_capabilities(program_id))

    @_survives_damage
    def program_roles(self, program_ids: Sequence[str]) -> dict[str, tuple[bool, str]]:
        """For each hardware program the catalog has: whether its hardware is a coupler and
        the mask version of its application ("" for none)."""
        from xknxeditor.catalog.models import HardwareProgram

        roles: dict[str, tuple[bool, str]] = {}
        with Session(self._engine) as db:
            for program_id in set(program_ids):
                program = db.get(HardwareProgram, program_id)
                if program is None:
                    continue
                application = program.application
                roles[program_id] = (
                    bool(program.hardware.is_coupler),
                    (application.mask_version or "") if application else "",
                )
        return roles

    @_survives_damage
    def program_power(
        self, program_ids: Sequence[str]
    ) -> dict[str, tuple[float | None, bool, bool]]:
        """For each hardware program the catalog has: its hardware's bus current (mA, None for
        none), whether it is a power supply, and whether it is a coupler."""
        from xknxeditor.catalog.models import HardwareProgram

        power: dict[str, tuple[float | None, bool, bool]] = {}
        with Session(self._engine) as db:
            for program_id in set(program_ids):
                program = db.get(HardwareProgram, program_id)
                if program is None:
                    continue
                hardware = program.hardware
                power[program_id] = (
                    hardware.bus_current,
                    bool(hardware.is_power_supply),
                    bool(hardware.is_coupler),
                )
        return power

    @_survives_damage
    def get_application_xml(self, program_id: str) -> tuple[bytes, str] | None:
        with Session(self._engine) as db:
            return get_application_xml(db, program_id)

    @_survives_damage
    def list_hardware_programs(self, hardware_id: str) -> list[ProgramSummary]:
        """Every program of a hardware with the application it loads."""
        with Session(self._engine) as db:
            return list_hardware_programs(db, hardware_id)

    @_survives_damage
    def get_replaces_versions(self, program_id: str) -> list[int]:
        """The application versions the program's application can update."""
        with Session(self._engine) as db:
            return get_replaces_versions(db, program_id)

    @_survives_damage
    def get_ip_config(self, program_id: str) -> str | None:
        """Who sets the IP configuration of the program's application: "Tool" or "Custom"
        (``IPConfig``); ``None`` when the catalog lacks it."""
        with Session(self._engine) as db:
            return get_ip_config(db, program_id)

    @_survives_damage
    def get_program_application_id(self, program_id: str) -> str | None:
        """The application id a hardware program loads, or ``None``."""
        with Session(self._engine) as db:
            return get_program_application_id(db, program_id)

    @_survives_damage
    def is_program_without_application(self, program_id: str) -> bool:
        """Whether a known hardware program loads no application (e.g. a power supply's)."""
        with Session(self._engine) as db:
            return is_program_without_application(db, program_id)

    @_survives_damage
    def application_facts(self, application_id: str) -> ApplicationFacts | None:
        """Read the application's header without decoding its program."""
        with Session(self._engine) as db:
            return get_application_facts(db, application_id)

    @_survives_damage
    def load_application(
        self, application_id: str, language: str | None = None
    ) -> Application:
        """Parse ``application_id`` on its own (any thread), with its evaluation tree when the
        parse cache keeps it; raises :class:`LookupError` when it cannot be loaded."""
        with Session(self._engine) as db:
            return load_application(db, application_id, language, self._parse_cache_dir)

    @_survives_damage
    def application_source(self, application_id: str) -> str | None:
        """What ``application_id`` is read from (stored product file and application id), the same
        for the same content on every machine; ``None`` when no program loads it."""
        with Session(self._engine) as db:
            return get_application_source(db, application_id)

    @property
    def parse_cache_dir(self) -> Path:
        """The catalog's persistent application parse cache directory."""
        return self._parse_cache_dir

    @_survives_damage
    def has_application(self, application_id: str) -> bool:
        """Whether a hardware program loads ``application_id`` (so it can be resolved)."""
        with Session(self._engine) as db:
            return bool(
                db.scalar(
                    select(
                        exists().where(HardwareProgram.application_id == application_id)
                    )
                )
            )

    @_survives_damage
    def get_program_source(self, program_id: str) -> tuple[str, str] | None:
        """Return ``(knxprod_path, manufacturer_id)`` for a program id, or ``None``."""
        with Session(self._engine) as db:
            return get_program_source(db, program_id)

    @_survives_damage
    def has_product(self, product_id: str) -> bool:
        """Whether the catalog has the product ``product_id`` of a hardware (its order number and
        text), whatever file it is in."""
        with Session(self._engine) as db:
            return db.get(HardwareProduct, product_id) is not None

    @_survives_damage
    def get_product_source(
        self, product_id: str, program_id: str
    ) -> tuple[str, str] | None:
        """As :meth:`get_program_source`, with the file that has the product ``product_id``."""
        with Session(self._engine) as db:
            return get_product_source(db, product_id, program_id)

    @_survives_damage
    def product_archive(
        self, program_id: str, product_id: str | None = None
    ) -> bytes | None:
        """A ``.knxprod`` with the product data of hardware program ``program_id``: its stored
        archive with only the manufacturer of its hardware and that of its application program.
        With ``product_id`` the archive that has this product (see :meth:`get_product_source`).
        ``None`` when the program is unknown.

        Raises :class:`OSError` when the stored archive cannot be read,
        :class:`~xknxeditor.catalog.core.product_members.NoCatalogError` when its manufacturer has
        no ``Catalog.xml`` there (product data from a project without one), and
        :class:`~xknxeditor.prod.errors.ArchiveError` when the result is otherwise no ``.knxprod``
        that can be imported again."""
        from xknxeditor.prod.archive import Archive

        with Session(self._engine) as db:
            source = (
                get_program_source(db, program_id)
                if product_id is None
                else get_product_source(db, product_id, program_id)
            )
            application_id = get_program_application_id(db, program_id)
        if source is None:
            return None
        path, manufacturer_id = source
        manufacturers = {manufacturer_id}
        if application_id is not None:
            manufacturers.add(application_id.split("_", 1)[0])
        content = product_members(Path(path).read_bytes(), manufacturers)
        with Archive(content, require_catalog=False) as archive:
            for manufacturer in archive.manufacturer_ids:
                if not archive.has_catalog(manufacturer) and archive.needs_catalog(
                    manufacturer
                ):
                    raise NoCatalogError(manufacturer)
        Archive(content).close()  # what a .knxprod import checks
        return content

    @_survives_damage
    def get_factory_image(self, program_id: str) -> FactoryData | None:
        """The image devices of a hardware program leave the factory with (its
        ``LoadedImage``) and its stamp, or ``None`` when the product has no image."""
        with Session(self._engine) as db:
            return get_factory_image(db, program_id)

    @_survives_damage
    def product_text(
        self, program_id: str, product_id: str, language: str
    ) -> str | None:
        """The name of product ``product_id`` (of hardware program ``program_id``) in
        ``language`` ("de-DE"), or ``None`` when it has no other text in that language."""
        with Session(self._engine) as db:
            return get_product_text(db, program_id, product_id, language)

    @_survives_damage
    def get_application_detail(self, program_id: str) -> Application | None:
        with Session(self._engine) as db:
            return get_application_detail(db, program_id)

    @_survives_damage
    def get_second_application(self, program_id: str) -> Application | None:
        """The hardware program's second application program (its PEI program), if any."""
        with Session(self._engine) as db:
            return get_second_application_detail(db, program_id)

    # --- catalog sections -------------------------------------------------

    @_survives_damage
    def list_catalog_sections(self, manufacturer_id: str) -> Sequence[CatalogSection]:
        with Session(self._engine) as db:
            return list_catalog_sections(db, manufacturer_id)

    @_survives_damage
    def catalog_tree(self, manufacturer_id: str) -> list[CatalogSectionNode]:
        """Nested catalog-section tree for a manufacturer."""
        with Session(self._engine) as db:
            return build_catalog_tree(list_catalog_sections(db, manufacturer_id))

    @_survives_damage
    def collect_section_ids(self, section_id: str) -> list[str]:
        with Session(self._engine) as db:
            return collect_section_ids(db, section_id)

    # --- applications -----------------------------------------------------

    @_survives_damage
    def list_applications(self) -> list[ApplicationSummary]:
        """App-first listing of all applications with their manufacturer."""
        with Session(self._engine) as db:
            return list_applications(db)

    @_survives_damage
    def list_products(self) -> list[ProductSummary]:
        """All orderable products with program/application refs."""
        with Session(self._engine) as db:
            return list_products(db)

    @_survives_damage
    def import_knxprod_contents(
        self,
        content: bytes,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
        parsed: ParsedMembers | None = None,
        differing: Callable[[DifferingProgram], None] | None = None,
    ) -> tuple[list[ProductSummary], frozenset[tuple[str, str]]]:
        """Import a product archive and return every product version it provides, and which of them
        (product and hardware program) are new in the catalog. ``parsed`` is what
        ``parse_archives_ahead`` parsed of the same content into :attr:`parse_cache_dir`.
        ``differing`` hears the hardware
        programs the catalog has from a project with other product data than the archive."""
        content = product_members(content)
        provided = archive_versions(content)
        with self._import_lock:
            before = self._known_versions(provided.versions)
            upload_knxprod(
                content,
                self._knxprod_dir,
                self._engine,
                cache_dir=self._parse_cache_dir,
                cancel=cancel,
                progress=progress,
                parsed_share=parsed_share,
                parsed=parsed,
                provided=provided,
                differing=differing,
            )
            return self._imported_versions(provided.versions, before)

    @_survives_damage
    def _known_versions(self, versions: frozenset[tuple[str, str]]) -> KnownVersions:
        with Session(self._engine) as db:
            return known_versions(db, versions)

    @_survives_damage
    def _imported_versions(
        self, versions: frozenset[tuple[str, str]], before: KnownVersions
    ) -> tuple[list[ProductSummary], frozenset[tuple[str, str]]]:
        with Session(self._engine) as db:
            return imported_versions(db, versions, before)

    def products_for_archive(self, content: bytes) -> list[ProductSummary]:
        """Every product version of the catalog that the ``.knxprod`` ``content`` provides,
        whichever file the catalog has it from."""
        return self._products_for_versions(
            archive_versions(product_members(content)).versions
        )

    @_survives_damage
    def _products_for_versions(
        self, versions: frozenset[tuple[str, str]]
    ) -> list[ProductSummary]:
        with Session(self._engine) as db:
            return products_for_versions(db, versions)

    @_survives_damage
    def product_facts(self, program_id: str) -> ProductFacts | None:
        """Mask version, KNX Secure, registration number/date and media for a hardware program."""
        with Session(self._engine) as db:
            return product_facts(db, program_id)

    @_survives_damage
    def get_application(
        self, application_id: str, language: str | None = None
    ) -> Application | None:
        """Resolve an application id to its parsed IR, or ``None``.

        ``language`` selects label locale. The XML parse result is
        content-addressed and cached on disk next to the .knxprod store."""
        with Session(self._engine) as db:
            return get_application_detail_by_id(
                db, application_id, language, cache_dir=self._parse_cache_dir
            )

    @_survives_damage
    def find_products_for_application(
        self,
        *,
        manufacturer_id: str,
        application_number: int,
        application_version: int | None = None,
        mask_version: str | None = None,
    ) -> list[ProductSummary]:
        """Candidate products matching an application id read off a device."""
        with Session(self._engine) as db:
            return find_products_for_application(
                db,
                manufacturer_id=manufacturer_id,
                application_number=application_number,
                application_version=application_version,
                mask_version=mask_version,
            )
