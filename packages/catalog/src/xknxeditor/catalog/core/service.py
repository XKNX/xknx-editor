"""High-level facade that owns the engine/store and wraps every core operation."""

from __future__ import annotations

import threading
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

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
    ProductFacts,
    ProductSummary,
    find_products_for_application,
    list_products,
    product_facts,
    products_for_versions,
)
from xknxeditor.catalog.core.upload import (
    StoreTidying,
    parse_ahead,
    tidy_store,
    upload_knxprod,
)
from xknxeditor.catalog.db import knxprod_dir_for, make_engine, url_for
from xknxeditor.catalog.models import (
    CatalogSection,
    Hardware,
    HardwareProgram,
    Manufacturer,
)
from xknxeditor.prod import Application

if TYPE_CHECKING:
    from xknxeditor.prod.loader import ParsedMembers
    from xknxeditor.prod.registry import ApplicationFacts


class CatalogService:
    """Database-owning facade: one session per method call, no manual engine threading."""

    def __init__(
        self, db_path: str | Path, parse_cache_dir: Path | None = None
    ) -> None:
        db_path = Path(db_path)
        self._engine = make_engine(url_for(db_path))
        self._knxprod_dir = knxprod_dir_for(db_path)
        # One import at a time: two threads would both add what they have in common.
        self._import_lock = threading.Lock()
        # Content-addressed cache for parsed application IR (see product.parse_cache): where the
        # app keeps its caches, else next to the .knxprod store it belongs to.
        self._parse_cache_dir = parse_cache_dir or self._knxprod_dir.parent / "ir_cache"

    def close(self) -> None:
        """Release the database file (its pooled connections); later calls reconnect."""
        self._engine.dispose()

    # --- ingest -----------------------------------------------------------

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

    def tidy_store(self, now: float | None = None) -> StoreTidying:
        """Rewrite stored archives that still hold a project (once per catalog) and remove store
        files nothing refers to that are older than an hour (see
        :func:`~xknxeditor.catalog.core.upload.tidy_store`)."""
        return tidy_store(self._engine, self._knxprod_dir, now)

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

    def list_manufacturers(self) -> Sequence[Manufacturer]:
        with Session(self._engine) as db:
            return list_manufacturers(db)

    def get_manufacturer(self, manufacturer_id: str) -> Manufacturer | None:
        with Session(self._engine) as db:
            return get_manufacturer(db, manufacturer_id)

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

    def list_hardware(
        self, filters: HardwareFilters | None = None
    ) -> Sequence[Hardware]:
        with Session(self._engine) as db:
            return list_hardware(db, filters)

    def get_hardware(self, hardware_id: str) -> Hardware | None:
        with Session(self._engine) as db:
            return get_hardware(db, hardware_id)

    def get_hardware_program(
        self, hardware_id: str, program_id: str
    ) -> HardwareProgram | None:
        with Session(self._engine) as db:
            return get_hardware_program(db, hardware_id, program_id)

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

    def get_application_xml(self, program_id: str) -> tuple[bytes, str] | None:
        with Session(self._engine) as db:
            return get_application_xml(db, program_id)

    def list_hardware_programs(self, hardware_id: str) -> list[ProgramSummary]:
        """Every program of a hardware with the application it loads."""
        with Session(self._engine) as db:
            return list_hardware_programs(db, hardware_id)

    def get_replaces_versions(self, program_id: str) -> list[int]:
        """The application versions the program's application can update."""
        with Session(self._engine) as db:
            return get_replaces_versions(db, program_id)

    def get_ip_config(self, program_id: str) -> str | None:
        """Who sets the IP configuration of the program's application: "Tool" or "Custom"
        (``IPConfig``); ``None`` when the catalog lacks it."""
        with Session(self._engine) as db:
            return get_ip_config(db, program_id)

    def get_program_application_id(self, program_id: str) -> str | None:
        """The application id a hardware program loads, or ``None``."""
        with Session(self._engine) as db:
            return get_program_application_id(db, program_id)

    def is_program_without_application(self, program_id: str) -> bool:
        """Whether a known hardware program loads no application (e.g. a power supply's)."""
        with Session(self._engine) as db:
            return is_program_without_application(db, program_id)

    def application_facts(self, application_id: str) -> ApplicationFacts | None:
        """Read the application's header without decoding its program."""
        with Session(self._engine) as db:
            return get_application_facts(db, application_id)

    def load_application(
        self, application_id: str, language: str | None = None
    ) -> Application:
        """Parse ``application_id`` on its own (any thread), with its evaluation tree when the
        parse cache keeps it; raises :class:`LookupError` when it cannot be loaded."""
        with Session(self._engine) as db:
            return load_application(db, application_id, language, self._parse_cache_dir)

    def application_source(self, application_id: str) -> str | None:
        """What ``application_id`` is read from (stored product file and application id), the same
        for the same content on every machine; ``None`` when no program loads it."""
        with Session(self._engine) as db:
            return get_application_source(db, application_id)

    @property
    def parse_cache_dir(self) -> Path:
        """The catalog's persistent application parse cache directory."""
        return self._parse_cache_dir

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

    def get_program_source(self, program_id: str) -> tuple[str, str] | None:
        """Return ``(knxprod_path, manufacturer_id)`` for a program id, or ``None``."""
        with Session(self._engine) as db:
            return get_program_source(db, program_id)

    def product_archive(self, program_id: str) -> bytes | None:
        """A ``.knxprod`` with the product data of hardware program ``program_id``: its stored
        archive with only the manufacturer of its hardware and that of its application program.
        ``None`` when the program is unknown.

        Raises :class:`OSError` when the stored archive cannot be read,
        :class:`~xknxeditor.catalog.core.product_members.NoCatalogError` when its manufacturer has
        no ``Catalog.xml`` there (product data from a project without one), and
        :class:`~xknxeditor.prod.errors.ArchiveError` when the result is otherwise no ``.knxprod``
        that can be imported again."""
        from xknxeditor.prod.archive import Archive

        with Session(self._engine) as db:
            source = get_program_source(db, program_id)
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

    def get_factory_image(self, program_id: str) -> FactoryData | None:
        """The image devices of a hardware program leave the factory with (its
        ``LoadedImage``) and its stamp, or ``None`` when the product has no image."""
        with Session(self._engine) as db:
            return get_factory_image(db, program_id)

    def product_text(
        self, program_id: str, product_id: str, language: str
    ) -> str | None:
        """The name of product ``product_id`` (of hardware program ``program_id``) in
        ``language`` ("de-DE"), or ``None`` when it has no other text in that language."""
        with Session(self._engine) as db:
            return get_product_text(db, program_id, product_id, language)

    def get_application_detail(self, program_id: str) -> Application | None:
        with Session(self._engine) as db:
            return get_application_detail(db, program_id)

    def get_second_application(self, program_id: str) -> Application | None:
        """The hardware program's second application program (its PEI program), if any."""
        with Session(self._engine) as db:
            return get_second_application_detail(db, program_id)

    # --- catalog sections -------------------------------------------------

    def list_catalog_sections(self, manufacturer_id: str) -> Sequence[CatalogSection]:
        with Session(self._engine) as db:
            return list_catalog_sections(db, manufacturer_id)

    def catalog_tree(self, manufacturer_id: str) -> list[CatalogSectionNode]:
        """Nested catalog-section tree for a manufacturer."""
        with Session(self._engine) as db:
            return build_catalog_tree(list_catalog_sections(db, manufacturer_id))

    def collect_section_ids(self, section_id: str) -> list[str]:
        with Session(self._engine) as db:
            return collect_section_ids(db, section_id)

    # --- applications -----------------------------------------------------

    def list_applications(self) -> list[ApplicationSummary]:
        """App-first listing of all applications with their manufacturer."""
        with Session(self._engine) as db:
            return list_applications(db)

    def list_products(self) -> list[ProductSummary]:
        """All orderable products with program/application refs."""
        with Session(self._engine) as db:
            return list_products(db)

    def import_knxprod_contents(
        self,
        content: bytes,
        *,
        cancel: threading.Event | None = None,
        progress: Callable[[int, int], None] | None = None,
        parsed_share: Callable[[float], None] | None = None,
    ) -> tuple[list[ProductSummary], list[ProductSummary]]:
        """Import a product archive and return its catalog versions before and after the import."""
        content = product_members(content)
        provided = archive_versions(content)
        with self._import_lock:
            before = self._products_for_versions(provided.versions)
            upload_knxprod(
                content,
                self._knxprod_dir,
                self._engine,
                cache_dir=self._parse_cache_dir,
                cancel=cancel,
                progress=progress,
                parsed_share=parsed_share,
                provided=provided,
            )
            return before, self._products_for_versions(provided.versions)

    def products_for_archive(self, content: bytes) -> list[ProductSummary]:
        """Every product version of the catalog that the ``.knxprod`` ``content`` provides,
        whichever file the catalog has it from."""
        return self._products_for_versions(
            archive_versions(product_members(content)).versions
        )

    def _products_for_versions(
        self, versions: frozenset[tuple[str, str]]
    ) -> list[ProductSummary]:
        with Session(self._engine) as db:
            return products_for_versions(db, versions)

    def product_facts(self, program_id: str) -> ProductFacts | None:
        """Mask version, KNX Secure, registration number/date and media for a hardware program."""
        with Session(self._engine) as db:
            return product_facts(db, program_id)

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
