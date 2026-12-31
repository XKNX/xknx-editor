"""Ingest .knxprod archives into the catalog DB via the product Registry."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import logging
import os
import threading
import time
import zipfile
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, exists, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from xknxeditor.catalog.core.applications import archive_application_source
from xknxeditor.catalog.core.archive_versions import (
    ArchiveVersions,
    archive_versions,
    uncataloged_versions,
)
from xknxeditor.catalog.core.product_members import (
    has_other_members,
    product_members,
)
from xknxeditor.catalog.core.project_products import (
    DifferingProgram,
    programs_differing_from,
)
from xknxeditor.catalog.core.stored_files import (
    PROJECT_MARK,
    is_available,
    mark_project_file,
    resolve_stored,
    stored_name,
    stored_paths,
    unmark_project_file,
)
from xknxeditor.catalog.core.translated_names import (
    mark_names_read,
    read_stored_names,
    store_names,
)
from xknxeditor.catalog.damage import REPLACEMENT_PREFIX, tells_damage
from xknxeditor.catalog.db import STORE_NOT_TAKEN_IN
from xknxeditor.catalog.models import (
    Application,
    CatalogMarker,
    CatalogSection,
    CatalogSectionProduct,
    Hardware,
    HardwareProduct,
    HardwareProgram,
    HardwareProgramCouplerCapability,
    HardwareProgramMediumType,
    Manufacturer,
    ProductFile,
    UncatalogedProduct,
)
from xknxeditor.prod import DeviceProgram, Registry, load
from xknxeditor.prod.errors import ArchiveError, check_cancelled
from xknxeditor.prod.loader import ParsedMembers
from xknxeditor.prod.loader import parse_ahead as parse_members_ahead
from xknxeditor.prod.parse_cache import CacheReference

logger = logging.getLogger(__name__)


def _ingest_manufacturers(session: Session, reg: Registry) -> None:
    names = reg.master.manufacturers
    mids = set(reg.manufacturer_to_hardware) | set(reg.manufacturer_to_section)
    for mid in mids:
        session.merge(Manufacturer(id=mid, name=names.get(mid)))


def _ingest_applications(session: Session, reg: Registry) -> None:
    # From the facts the load kept: the parsed programs are not in memory any more. An
    # application the catalog has stays as it is (see _ingest_program).
    for app in reg.applications.values():
        if session.get(Application, app.id) is not None:
            continue
        facts = app.facts
        session.merge(
            Application(
                id=app.id,
                name=app.name,
                application_number=facts.application_number,
                application_version=facts.application_version,
                mask_version=facts.mask_version,
                is_secure_enabled=facts.is_secure_enabled,
            )
        )


def _unreadable_programs(reg: Registry, unreadable: set[str]) -> set[str]:
    """The hardware programs whose application is one of ``unreadable``, the application XMLs that
    could not be read."""
    return {
        program.id
        for program in reg.programs.values()
        if not any(a in reg.applications for a in program.application_ref_ids)
        and any(a in unreadable for a in program.application_ref_ids)
    }


def _loads_application(session: Session, program_id: str) -> bool:
    """Whether the catalog has the hardware program ``program_id`` with an application."""
    program = session.get(HardwareProgram, program_id)
    return program is not None and program.application_id is not None


def _ingest_hardware(
    session: Session,
    reg: Registry,
    knxprod_path: str,
    project_mode: bool,
    left_out: set[str],
) -> None:
    known_app_ids = set(reg.applications)
    for mfr_id, hardware_ids in reg.manufacturer_to_hardware.items():
        for hardware_id in hardware_ids:
            hw = reg.hardware[hardware_id]
            raw = hw.raw
            products = list(reg.products_for_hardware(hardware_id).values())
            product = products[0] if products else None
            session.merge(
                Hardware(
                    id=hw.id,
                    manufacturer_id=mfr_id,
                    name=product.name if product else hw.name,
                    order_number=product.order_number if product else None,
                    is_rail_mounted=product.rail_mounted if product else None,
                    width_mm=product.width_mm if product else None,
                    description=product.raw.visible_description if product else None,
                    default_language=product.raw.default_language if product else None,
                    serial_number=raw.serial_number,
                    version_number=raw.version_number,
                    bus_current=raw.bus_current,
                    has_application_program=raw.has_application_program,
                    is_coupler=raw.is_coupler,
                    is_power_supply=raw.is_power_supply,
                    is_ip_enabled=raw.is_ipenabled,
                    no_download_without_plugin=raw.no_download_without_plugin,
                )
            )
            # Each product's own order number: the products of one hardware differ in it.
            for each in products:
                session.merge(
                    HardwareProduct(
                        id=each.id,
                        hardware_id=hw.id,
                        order_number=each.order_number,
                        is_rail_mounted=each.rail_mounted,
                        width_mm=each.width_mm,
                    )
                )
            for program in reg.programs_for_hardware(hardware_id).values():
                if program.id in left_out:
                    # Without its application it would count as a product that has none. Not in
                    # the catalog, it is taken from the next file that has it.
                    continue
                _ingest_program(
                    session,
                    hw.id,
                    program,
                    _program_media(reg, program),
                    knxprod_path,
                    known_app_ids,
                    project_mode,
                )


def _program_media(reg: Registry, program: DeviceProgram) -> list[str]:
    """The media of a hardware program: the ones it names, else (older product data names none)
    the media the master data declares for its application's mask version."""
    named = [str(medium) for medium in program.raw.medium_types or []]
    if named:
        return named
    for app_id in program.application_ref_ids:
        app = reg.applications.get(app_id)
        if app is not None and (mask := app.facts.mask_version):
            return list(reg.master.mask_mediums(mask))
    return []


def _keeps_source(
    existing: HardwareProgram, app_id: str | None, store: Path, project_mode: bool
) -> bool:
    """Whether a hardware program the catalog has stays with its product file when another file
    declares it again (with the application ``app_id``): while that file is there and gives it
    an application (or the other gives none either). In project mode it also stays without that
    file when the project does not bring its application."""
    if project_mode and existing.application_id is not None and app_id is None:
        return True
    if existing.application_id is None and app_id is not None:
        return False
    return is_available(existing.knxprod_path, store)


def _registration_date(value: object) -> datetime.date | None:
    """The day of a registration date: an ``xs:date``, or, as older products write it, a date
    with a time (``2005-03-10T00:00:00``), which stays a plain string. ``None`` when there is
    none or it is no date."""
    if value is None or value == "":
        return None
    to_date = getattr(value, "to_date", None)
    if callable(to_date):
        day = to_date()
        return day if isinstance(day, datetime.date) else None
    try:
        return datetime.date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _ingest_program(
    session: Session,
    hardware_id: str,
    program: DeviceProgram,
    media: list[str],
    knxprod_path: str,
    known_app_ids: set[str],
    project_mode: bool,
) -> None:
    # Only reference an application that was actually ingested. Project-embedded product data
    # (.knxproj) ships Hardware.xml listing every program but only the application XMLs the project
    # uses, so a program may name an absent app; writing that id would violate the FK
    # (applications.id) and roll back the whole ingest.
    app_id = next((a for a in program.application_ref_ids if a in known_app_ids), None)

    existing = session.get(HardwareProgram, program.id)
    if existing is not None and _keeps_source(
        existing, app_id, Path(knxprod_path).parent, project_mode
    ):
        # Already ingested (e.g. from a full .knxprod carrying Catalog.xml + baggages). A leaner
        # project archive must not overwrite it: that would downgrade the source path and could null
        # a resolved application_id. Project-mode ingest only ADDS programs that are missing, or
        # whose product file is. Nor does another product file that declares the program again: its
        # application, of the same id, may differ (other texts, other flags), and the devices built
        # from the first would change with it. A program whose file is gone, or which had no
        # application, takes the new one.
        return

    reg_status = reg_number = reg_date = None
    info = program.raw.registration_info
    if info is not None:
        reg_status = info.registration_status.value
        reg_number = info.registration_number
        reg_date = _registration_date(info.registration_date)

    session.merge(
        HardwareProgram(
            id=program.id,
            hardware_id=hardware_id,
            application_id=app_id,
            knxprod_path=knxprod_path,
            registration_status=reg_status,
            registration_number=reg_number,
            registration_date=reg_date,
        )
    )
    for medium_type in media:
        session.merge(
            HardwareProgramMediumType(
                hardware_program_id=program.id, medium_type=medium_type
            )
        )
    for capability in program.raw.coupler_capabilities or []:
        session.merge(
            HardwareProgramCouplerCapability(
                hardware_program_id=program.id,
                capability=str(getattr(capability, "value", capability)),
            )
        )


def _ingest_catalog(session: Session, reg: Registry, left_out: set[str]) -> None:
    for mfr_id, section_ids in reg.manufacturer_to_section.items():
        for section_id in section_ids:
            section = reg.catalog_sections[section_id]
            session.merge(
                CatalogSection(
                    id=section.id,
                    manufacturer_id=mfr_id,
                    parent_id=section.parent_id,
                    name=section.name or section.id,
                    number=section.number,
                )
            )
            for item in reg.items_for_section(section_id).values():
                program_id = item.hardware2_program_ref_id
                if program_id in left_out and (
                    session.get(HardwareProgram, program_id) is None
                ):
                    continue
                if program_id:
                    session.merge(
                        CatalogSectionProduct(
                            id=item.id,
                            section_id=section.id,
                            hardware_program_id=program_id,
                            product_ref_id=item.product_ref_id,
                            name=item.name,
                        )
                    )


def _list_uncataloged(
    session: Session, uncataloged: Mapping[tuple[str, str], str | None]
) -> None:
    """Keep the versions ``uncataloged`` (see :class:`ArchiveVersions`), so the catalog's list
    shows them, and forget each one the catalog items tell better: they name the version itself,
    or both its product and its hardware program, but not together. Product data without
    ``Catalog.xml`` does not tell which products of a hardware go with which of its programs."""
    session.flush()
    for (product, program), name in sorted(uncataloged.items()):
        session.execute(
            sqlite_insert(UncatalogedProduct)
            .values(product_ref_id=product, hardware_program_id=program, name=name)
            .on_conflict_do_nothing()
        )
    item = CatalogSectionProduct
    session.execute(
        delete(UncatalogedProduct).where(
            exists().where(item.product_ref_id == UncatalogedProduct.product_ref_id),
            exists().where(
                item.hardware_program_id == UncatalogedProduct.hardware_program_id,
                item.product_ref_id.is_not(None),
            ),
        )
    )


def _keep_product_files(
    session: Session, versions: Collection[tuple[str, str]], path: str, store: Path
) -> None:
    """Note ``path`` as the file of each of ``versions`` (product and hardware program) whose
    program the catalog has. As a program (see :func:`_keeps_source`), a product stays with the
    file it was first imported from while that is there."""
    session.flush()
    programs = _known_programs(session, {program for _, program in versions})
    available: dict[str, bool] = {}
    for product, program in sorted(versions):
        if program not in programs:
            continue
        row = session.get(ProductFile, (product, program))
        if row is None:
            session.add(
                ProductFile(
                    product_ref_id=product,
                    hardware_program_id=program,
                    knxprod_path=path,
                )
            )
            continue
        known = row.knxprod_path
        if known not in available:
            available[known] = is_available(known, store)
        if not available[known]:
            row.knxprod_path = path


def _known_programs(session: Session, ids: set[str]) -> set[str]:
    return {
        program
        for chunk in _chunks(frozenset(ids))
        for program in session.scalars(
            select(HardwareProgram.id).where(HardwareProgram.id.in_(chunk))
        )
    }


def _stored_path(dest_dir: Path, content: bytes) -> Path:
    """Where the store keeps ``content``: named by its content hash."""
    return dest_dir / f"{hashlib.sha3_256(content).hexdigest()}.knxprod"


def _referenced(session: Session, path: Path) -> bool:
    """Whether a hardware program or a product has its product data in ``path``."""
    return any(
        session.scalar(select(exists().where(table.knxprod_path == str(path))))
        for table in (HardwareProgram, ProductFile)
    )


# Ids asked for in one query, well below SQLite's limit of parameters.
_IDS_PER_QUERY = 500


def _chunks(ids: frozenset[str]) -> list[list[str]]:
    ordered = sorted(ids)
    return [
        ordered[start : start + _IDS_PER_QUERY]
        for start in range(0, len(ordered), _IDS_PER_QUERY)
    ]


def _in_catalog(
    session: Session, provided: ArchiveVersions, store: Path, *, project_mode: bool
) -> bool:
    """Whether ingesting an archive that provides ``provided`` would change nothing: the catalog
    has every catalog item of it, and every hardware program as :func:`_ingest_program` keeps it
    (one whose file is there, with an application; in project mode only when the archive holds
    one), and a file that is there for every product (see :func:`_keep_product_files`). An archive
    without hardware programs is always ingested."""
    if not provided.programs:
        return False
    items = 0
    for chunk in _chunks(provided.items):
        items += len(
            session.scalars(
                select(CatalogSectionProduct.id).where(
                    CatalogSectionProduct.id.in_(chunk)
                )
            ).all()
        )
    if items != len(provided.items):
        return False
    programs: list[HardwareProgram] = []
    for chunk in _chunks(provided.programs):
        programs.extend(
            session.scalars(
                select(HardwareProgram).where(HardwareProgram.id.in_(chunk))
            ).all()
        )
    if len(programs) != len(provided.programs):
        return False
    if any(
        p.application_id is None and (not project_mode or p.id in provided.loadable)
        for p in programs
    ):
        return False
    files: dict[tuple[str, str], str] = {}
    for chunk in _chunks(frozenset(product for product, _ in provided.versions)):
        files.update(
            ((product, program), path)
            for product, program, path in session.execute(
                select(
                    ProductFile.product_ref_id,
                    ProductFile.hardware_program_id,
                    ProductFile.knxprod_path,
                ).where(ProductFile.product_ref_id.in_(chunk))
            )
        )
    if not files.keys() >= provided.versions:
        return False
    paths = {p.knxprod_path for p in programs}
    paths |= {files[version] for version in provided.versions}
    return all(is_available(path, store) for path in paths)


def write_stored(path: Path, content: bytes) -> os.stat_result | None:
    """Store ``content`` at ``path`` unless it is there already.

    Written to ``<name>.<pid>-<thread>.tmp`` and renamed, so the file under its name is always
    complete. A file of the name with another size (cut short by an older version that wrote it in
    place) is written again: the name is the content's hash, so its size is known. A file that is there
    already is dated now, so the store's tidying (which removes unreferenced files by their age)
    does not remove it while the import that uses it is not committed yet. Returns the stat of
    a file written by this call, or None when using the existing file."""
    with contextlib.suppress(FileNotFoundError):
        if path.stat().st_size == len(content):
            with contextlib.suppress(OSError):
                os.utime(path)
            return None
    path.parent.mkdir(parents=True, exist_ok=True)
    # Its own file per thread: a download is imported while another import may run.
    partial = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        partial.write_bytes(content)
        stat = partial.stat()
        partial.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            partial.unlink()
        raise
    return stat


def parse_ahead(
    content: bytes,
    dest_dir: Path,
    engine: Engine,
    cache_dir: Path,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    parsed_share: Callable[[float], None] | None = None,
) -> ParsedMembers:
    """Parse the application programs of the product data in ``content`` (a ``.knxproj``) into the
    parse cache in helper processes, for :func:`upload_knxprod` with ``require_catalog=False`` to
    get as ``parsed`` later. Nothing is stored, and nothing parsed when the catalog has all of it
    or no helper processes are needed (see :func:`xknxeditor.prod.loader.parse_ahead`)."""
    content = product_members(content)
    provided = archive_versions(content, require_catalog=False)
    with Session(engine) as session:
        if _in_catalog(session, provided, dest_dir, project_mode=True):
            return {}
    return parse_members_ahead(
        content,
        cache_dir,
        cancel=cancel,
        progress=progress,
        parsed_share=parsed_share,
    )


def upload_knxprod(
    content: bytes,
    dest_dir: Path,
    engine: Engine,
    *,
    require_catalog: bool = True,
    cache_dir: Path | None = None,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    parsed_share: Callable[[float], None] | None = None,
    provided: ArchiveVersions | None = None,
    parsed: ParsedMembers | None = None,
    unreadable: Callable[[str], None] | None = None,
    differing: Callable[[DifferingProgram], None] | None = None,
) -> Path:
    """Ingest .knxprod bytes into the database behind ``engine``. Returns the path the content is
        stored at, or would be: an archive no hardware program or product refers to is not stored.

        Setting ``cancel`` stops the ingest with :class:`ImportCancelled` up to the moment it writes;
        nothing is stored then. ``progress`` hears the application programs parsed, out of how many,
    ``parsed_share`` the share (0 to 1) of their XML parsed.

        ``require_catalog=False`` ingests product data embedded in a ``.knxproj`` (which omits
        ``Catalog.xml``): hardware and applications are stored so devices resolve, only the catalog
        browse index is absent for those manufacturers.

        Idempotent: skips the ingest only when the catalog already has everything the content
        provides (see :func:`_in_catalog`), not merely when the stored file is present or some of its
        versions are in the catalog. So a re-import repopulates a catalog whose database was deleted
        while the file cache remained, and brings back a version deleted from the catalog while the
        others of the file kept its stored archive. The stored file is (re)written whenever a hardware
        program or a product refers to it and it is missing, since resolution reads it at runtime by path.

        Only the product data is stored (see :func:`product_members`): a ``.knxproj`` is stored without
        its project, and the content hash is that of what is stored. If ``provided`` is supplied,
        ``content`` must already contain only product data and ``provided`` must be its inventory
        under the same ``require_catalog`` setting. ``parsed`` is what :func:`parse_ahead` (or,
        of several files, ``parse_archives_ahead``) parsed of the same ``content`` before.

        An application program that cannot be read ends the ingest of a ``.knxprod`` with its error.
        From a ``.knxproj`` it is left out with its hardware programs, and all others are stored:
        ``unreadable`` hears the id of each hardware program left out that the catalog does not have
        with an application from elsewhere. A later import of a file that has it adds it.

        ``differing`` hears each hardware program the catalog has from a project with
        other application programs or another factory image than the ``.knxprod`` has, also of one
        that only shares an application program with it. It stays as it is.
    """
    if provided is None:
        content = product_members(content)
        provided = archive_versions(content, require_catalog=require_catalog)
    path = _stored_path(dest_dir, content)
    with Session(engine) as session:
        if not _in_catalog(
            session, provided, dest_dir, project_mode=not require_catalog
        ):
            cached_members: dict[tuple[str, str], CacheReference] = {}
            failed: set[str] = set()

            def leave_out(application_id: str, error: Exception) -> None:
                failed.add(application_id)
                logger.warning(
                    "application program %s cannot be read, left out: %s: %s",
                    application_id,
                    type(error).__name__,
                    error,
                )

            # Parsing can take minutes. Release this connection and its cached
            # pages so recovery can replace the file before the ingest.
            if engine.url.database and engine.url.database != ":memory:":
                session.invalidate()
            registry = load(
                content,
                require_catalog=require_catalog,
                cache_dir=cache_dir,
                cancel=cancel,
                progress=progress,
                parsed_share=parsed_share,
                cached_members=cached_members,
                parsed=parsed,
                unreadable=None if require_catalog else leave_out,
            )
            left_out = _unreadable_programs(registry, failed)
            logger.debug(
                "catalog import: %d bytes, %d manufacturers, %d hardware",
                len(content),
                len(set(registry.manufacturer_to_hardware)),
                len(registry.hardware),
            )
            known_file = _referenced(session, path)
            _ingest_manufacturers(session, registry)
            _ingest_applications(session, registry)
            _ingest_hardware(
                session,
                registry,
                str(path),
                project_mode=not require_catalog,
                left_out=left_out,
            )
            _ingest_catalog(session, registry, left_out)
            _list_uncataloged(
                session,
                {
                    version: name
                    for version, name in provided.uncataloged.items()
                    if version[1] not in left_out
                    or _loads_application(session, version[1])
                },
            )
            _keep_product_files(session, provided.versions, str(path), dest_dir)
            store_names(session, provided.names)
            # The last moment to stop: the session is not committed yet, so nothing is stored.
            check_cancelled(cancel)
            # Write the file BEFORE committing so a committed row never references a missing
            # archive (resolution reads it by path). A stray file from a failed commit is
            # harmless: dedup is DB-driven, so the next import re-ingests it, and the store's
            # tidying removes it once it is old (see tidy_store). When no hardware program or
            # product refers to it (a project whose products the catalog has already), it is not
            # stored at all.
            session.flush()
            if _referenced(session, path):
                mark_names_read(session, path.name)
            # Register aliases only when the stored file is known to have the parsed bytes.
            if (
                _referenced(session, path)
                and (stat := write_stored(path, content)) is not None
            ):
                for (manufacturer_id, app_id), reference in cached_members.items():
                    reference.remember(
                        archive_application_source(path, stat, manufacturer_id, app_id)
                    )
            if not require_catalog and not known_file and _referenced(session, path):
                mark_project_file(path)
            missing = [
                program_id
                for program_id in sorted(left_out)
                if not _loads_application(session, program_id)
            ]
            session.commit()
            logger.debug("catalog import committed: %s", path.name)
            if unreadable is not None:
                for program_id in missing:
                    unreadable(program_id)
        else:
            if _referenced(session, path):
                write_stored(path, content)
            if provided.uncataloged:
                # Deleted from the list since, or not listed by an older version.
                _list_uncataloged(session, provided.uncataloged)
                session.commit()
        if require_catalog:
            # Loaded as a product file now, whatever brought the same content before.
            unmark_project_file(path)
            for program in programs_differing_from(session, content, path, cache_dir):
                logger.warning(
                    "the product file has other data than %s, which is from a project",
                    program.program_id,
                )
                if differing is not None:
                    differing(program)
    return path


STORE_REWRITTEN = "store-without-projects"
UNCATALOGED_LISTED = "uncataloged-products-listed"
PRODUCT_FILES_NOTED = "product-files-noted"
# With the name of a stored file: a new catalog could not take its products over (see
# finish_taking_in), so it stays although nothing refers to it.
_KEPT_FILE = "kept-file:"
# A file this young may be another editor's import that has not committed yet (see tidy_store).
_UNREFERENCED_AGE = datetime.timedelta(hours=1)


@dataclass(frozen=True)
class StoreTidying:
    """What :func:`tidy_store` changed: archives rewritten without a project, files removed. With
    ``not_taken_in`` the catalog is new and lacks the products of the stored files, so none was
    removed."""

    rewritten: int = 0
    removed: int = 0
    not_taken_in: bool = False


def tidy_store(
    engine: Engine, dest_dir: Path, now: float | None = None
) -> StoreTidying:
    """Keep the store to the archives the catalog reads, with product data only.

    Once per catalog (marked in the database): each archive the hardware programs refer to that
    holds more than product data (stored whole from a ``.knxproj`` by an older version) is written
    again with its product data only, under the hash of the result, and its hardware programs are
    pointed at it. The old file is not removed then but dated now: an editor that is running
    already may still read it, and the removal of unreferenced files below takes it at a later
    start. Old temporary files from catalog replacement are cleaned up beside the catalog.

    Also once per catalog: the products an older version imported without a catalog item (from
    projects) are added to the catalog's list, the stored file of each product is noted (an older
    version kept only that of each hardware program), and once per stored file the names of its products in
    other languages, which an older version did not keep.

    At every call: files in ``dest_dir`` no hardware program or product refers to, and leftover ``.tmp``
    files, are removed when they are older than an hour (``now``: the time to measure from, as
    :func:`time.time`). A younger one may be the import of another editor using this catalog that
    has written its file and not committed yet.

    Nothing is removed while a new catalog has not taken over the stored files yet
    (``STORE_NOT_TAKEN_IN``), and never a file it could not take over.

    An archive or file that cannot be read, written or removed is left as it is (and logged). Each
    step can run twice, so another editor tidying the same catalog at the same time does no harm;
    a database it holds locked postpones the tidying to the next start."""
    # A crash while replacing the catalog may have left its temporary database
    # or journal beside it. Give another editor the same grace as for imports.
    limit = (time.time() if now is None else now) - _UNREFERENCED_AGE.total_seconds()
    for file in dest_dir.parent.glob(f"{REPLACEMENT_PREFIX}*"):
        if file.suffix in {".tmp", ".tmp-journal"}:
            with contextlib.suppress(OSError):
                if file.stat().st_mtime < limit:
                    file.unlink()
    rewritten = 0
    with Session(engine) as session:
        try:
            markers = set(session.scalars(select(CatalogMarker.name)))
            if STORE_REWRITTEN not in markers:
                rewritten, complete = _rewrite_archives(session, dest_dir)
                if complete:
                    _mark(session, STORE_REWRITTEN)
            if UNCATALOGED_LISTED not in markers and _list_imported_before(
                session, dest_dir
            ):
                _mark(session, UNCATALOGED_LISTED)
            if PRODUCT_FILES_NOTED not in markers and _note_product_files(
                session, dest_dir
            ):
                _mark(session, PRODUCT_FILES_NOTED)
            read_stored_names(session, dest_dir)
            if STORE_NOT_TAKEN_IN in markers:
                return StoreTidying(rewritten=rewritten, not_taken_in=True)
            kept = {name.removeprefix(_KEPT_FILE) for name in markers}
            used = referenced_files(session) | kept
        except SQLAlchemyError as exc:
            if tells_damage(exc):
                raise
            # E.g. the database locked by another editor: try again at the next start, and
            # remove nothing without knowing what is referenced.
            session.rollback()
            logger.warning("catalog store not tidied: %s", exc)
            return StoreTidying(rewritten=rewritten)
    removed = _remove_unreferenced(dest_dir, used, now)
    return StoreTidying(rewritten=rewritten, removed=removed)


def referenced_files(session: Session) -> set[str]:
    """The names of the stored files the hardware programs and the products refer to."""
    return {stored_name(path) for path in stored_paths(session)}


def finish_taking_in(session: Session, not_taken: Collection[str]) -> None:
    """Note that the catalog has taken over the stored files but those named ``not_taken``, which
    are kept, and commit."""
    for name in not_taken:
        session.execute(
            sqlite_insert(CatalogMarker)
            .values(name=f"{_KEPT_FILE}{name}")
            .on_conflict_do_nothing()
        )
    session.execute(
        delete(CatalogMarker).where(CatalogMarker.name == STORE_NOT_TAKEN_IN)
    )
    session.commit()


def _mark(session: Session, name: str) -> None:
    """Note that the one-time change ``name`` is done, and commit."""
    # Another editor on this catalog may have marked it at the same moment.
    session.execute(
        sqlite_insert(CatalogMarker).values(name=name).on_conflict_do_nothing()
    )
    session.commit()


def _list_imported_before(session: Session, dest_dir: Path) -> bool:
    """List the products of the archives that hold hardware programs without a catalog item.
    Whether every archive that is there could be read (else the next start tries again)."""
    complete = True
    item = CatalogSectionProduct
    stored = session.scalars(
        select(HardwareProgram.knxprod_path)
        .where(~exists().where(item.hardware_program_id == HardwareProgram.id))
        .distinct()
    ).all()
    uncataloged: dict[tuple[str, str], str | None] = {}
    for path in sorted(stored):
        try:
            uncataloged.update(uncataloged_versions(resolve_stored(path, dest_dir)))
        except PermissionError as exc:  # may work at the next start
            logger.warning("stored archive not read: %s: %s", stored_name(path), exc)
            complete = False
        except Exception as exc:  # missing or broken: nothing to list
            logger.warning(
                "stored archive not readable: %s: %s", stored_name(path), exc
            )
    _list_uncataloged(session, uncataloged)
    session.commit()
    return complete


def _note_product_files(session: Session, dest_dir: Path) -> bool:
    """Note which stored file has each product of a catalog of an older version. A product goes
    with the file of its hardware program when that has it. One that no stored file has stays
    without. Whether every archive that is there could be read (else the next start tries
    again)."""
    complete = True
    provided: dict[str, frozenset[tuple[str, str]]] = {}
    for path in sorted(
        session.scalars(select(HardwareProgram.knxprod_path).distinct())
    ):
        try:
            provided[path] = archive_versions(
                resolve_stored(path, dest_dir), require_catalog=False
            ).versions
        except PermissionError as exc:  # may work at the next start
            logger.warning("stored archive not read: %s: %s", stored_name(path), exc)
            complete = False
        except Exception as exc:  # missing or broken: nothing to note
            logger.warning(
                "stored archive not readable: %s: %s", stored_name(path), exc
            )
    own: dict[str, str] = {}
    for program, path in session.execute(
        select(HardwareProgram.id, HardwareProgram.knxprod_path)
    ):
        own[program] = path
    for path, versions in provided.items():
        of_program = {v for v in versions if own.get(v[1]) == path}
        _keep_product_files(session, of_program, path, dest_dir)
    for path, versions in provided.items():
        _keep_product_files(session, versions, path, dest_dir)
    session.commit()
    return complete


def _rewrite_archives(session: Session, dest_dir: Path) -> tuple[int, bool]:
    """Rewrite the referenced archives that hold a project; how many, and whether the rewrite is
    complete (else the next start tries again). A missing or broken archive has nothing to rewrite
    and does not keep it from completing; one that could not be written or committed does."""
    rewritten = 0
    complete = True
    stored = session.scalars(select(HardwareProgram.knxprod_path).distinct()).all()
    for old in sorted(stored):
        old_path = Path(resolve_stored(old, dest_dir))
        try:
            if not has_other_members(str(old_path)):
                continue
            content = product_members(old_path.read_bytes())
        except (FileNotFoundError, zipfile.BadZipFile, ArchiveError) as exc:
            logger.warning("stored archive not readable: %s: %s", old_path.name, exc)
            continue
        except OSError as exc:  # e.g. no permission: may work at the next start
            logger.warning("stored archive not read: %s: %s", old_path.name, exc)
            complete = False
            continue
        except Exception as exc:  # broken in another way (a name that is no UTF-8, …)
            logger.warning("stored archive not readable: %s: %s", old_path.name, exc)
            continue
        new_path = _stored_path(dest_dir, content)
        try:
            # The steps keep every state in between consistent: the new file is complete before
            # the programs point to it, and the old one goes only after they do (by its age).
            write_stored(new_path, content)
            session.execute(
                update(HardwareProgram)
                .where(HardwareProgram.knxprod_path == old)
                .values(knxprod_path=str(new_path))
            )
            session.execute(
                update(ProductFile)
                .where(ProductFile.knxprod_path == old)
                .values(knxprod_path=str(new_path))
            )
            session.commit()
        except (OSError, SQLAlchemyError) as exc:
            if tells_damage(exc):
                raise
            session.rollback()
            logger.warning("stored archive not rewritten: %s: %s", old_path.name, exc)
            complete = False
            continue
        with contextlib.suppress(OSError):
            os.utime(old_path)
        rewritten += 1
        logger.info(
            "stored archive rewritten without project data: %s -> %s",
            old_path.name,
            new_path.name,
        )
    return rewritten, complete


def _remove_unreferenced(
    dest_dir: Path, referenced: set[str], now: float | None
) -> int:
    """Remove the files of ``dest_dir`` not named in ``referenced`` that are old enough."""
    if not dest_dir.is_dir():
        return 0
    limit = (time.time() if now is None else now) - _UNREFERENCED_AGE.total_seconds()
    removed = 0
    try:
        files = list(dest_dir.iterdir())
    except OSError as exc:
        logger.warning("catalog store not listed: %s", exc)
        return 0
    for file in files:
        unused = file.suffix == ".tmp" or (
            file.suffix in (".knxprod", PROJECT_MARK)
            and file.with_suffix(".knxprod").name not in referenced
        )
        if not unused:
            continue
        try:
            if file.stat().st_mtime > limit:
                continue
            file.unlink()
        except OSError as exc:
            logger.warning("store file not removed: %s: %s", file.name, exc)
            continue
        removed += 1
        logger.info("unreferenced store file removed: %s", file.name)
    return removed
