"""Delete a product from the catalog and garbage-collect what it leaves unreferenced."""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, exists, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from xknxeditor.catalog.core.stored_files import (
    product_file,
    store_dir,
    stored_name,
    stored_paths,
    unmark_project_file,
)
from xknxeditor.catalog.models import (
    Application,
    CatalogSection,
    CatalogSectionProduct,
    Hardware,
    HardwareProduct,
    HardwareProgram,
    HardwareProgramCouplerCapability,
    HardwareProgramMediumType,
    Manufacturer,
    ProductFile,
    TranslatedName,
    UncatalogedProduct,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProductDeletion:
    """What deleting one product removes (or would remove) from the catalog."""

    product_ref_id: str
    removed_programs: list[str]
    # Application id of each removed program (None when it had none).
    program_applications: dict[str, str | None]
    removed_applications: list[str]
    removed_hardware: list[str]
    removed_sections: list[str]
    removed_manufacturers: list[str]
    removed_files: list[str]


@dataclass(frozen=True)
class _Program:
    id: str
    hardware_id: str
    application_id: str | None
    knxprod_path: str
    manufacturer_id: str


def _unused_files(session: Session, paths: set[str]) -> list[str]:
    """Those of ``paths`` in the catalog's store that no hardware program or product refers to.

    Files are compared by name: the same one is stored under another path when the data folder was
    moved in between. A file outside the store (of a copied data folder's original, or kept
    elsewhere on purpose) is not the catalog's to remove."""
    store = store_dir(session)
    files = {path for path in paths if Path(path).parent == store}
    if not files:
        return []
    used = {stored_name(path) for path in stored_paths(session)}
    return sorted(file for file in files if stored_name(file) not in used)


def _delete_uncataloged(
    session: Session, product_ref_id: str, hardware_program_id: str | None
) -> set[str]:
    """Take the product off the list of products without a catalog item; its programs there."""
    row = UncatalogedProduct
    selected = row.product_ref_id == product_ref_id
    if hardware_program_id is not None:
        selected &= row.hardware_program_id == hardware_program_id
    programs = set(session.scalars(select(row.hardware_program_id).where(selected)))
    session.execute(delete(row).where(selected))
    return programs


def _delete_product_files(
    session: Session,
    product_ref_id: str,
    hardware_program_id: str | None,
    kept_programs: set[str],
    removed_programs: list[str],
) -> set[str]:
    """Forget the files of the deleted product, but for ``kept_programs``, and those of all
    products of ``removed_programs``; the paths of these files."""
    row = ProductFile
    selected = row.product_ref_id == product_ref_id
    if hardware_program_id is not None:
        selected &= row.hardware_program_id == hardware_program_id
    selected &= row.hardware_program_id.not_in(kept_programs)
    selected |= row.hardware_program_id.in_(removed_programs)
    paths = {
        product_file(session, path)
        for path in session.scalars(select(row.knxprod_path).where(selected))
    }
    session.execute(delete(row).where(selected))
    return paths


def _in_use(session: Session, programs: set[str], needed: Collection[str]) -> set[str]:
    """The ``programs`` that are among ``needed`` or load an application program that is."""
    return {
        program
        for program, application in session.execute(
            select(HardwareProgram.id, HardwareProgram.application_id).where(
                HardwareProgram.id.in_(programs)
            )
        )
        if program in needed or application in needed
    }


def _delete_rows(
    session: Session,
    product_ref_id: str,
    hardware_program_id: str | None,
    needed: Collection[str],
) -> tuple[ProductDeletion, list[_Program]] | None:
    """Delete the product's rows and everything left unreferenced, without committing."""
    csp = CatalogSectionProduct
    selected = csp.product_ref_id == product_ref_id
    if hardware_program_id is not None:
        selected &= csp.hardware_program_id == hardware_program_id
    rows = session.execute(
        select(csp.section_id, csp.hardware_program_id, csp.id).where(selected)
    ).all()
    uncataloged = _delete_uncataloged(session, product_ref_id, hardware_program_id)
    if not rows and not uncataloged:
        return None
    section_ids = {section_id for section_id, _, _ in rows}
    program_ids = {program_id for _, program_id, _ in rows}
    # Whose translated names go too, with the products of the hardware removed below.
    unnamed = {item_id for _, _, item_id in rows}
    # A program that came with a project stays for the devices that use it.
    uncataloged -= program_ids
    in_use = _in_use(session, uncataloged, needed)
    program_ids |= uncataloged - in_use
    session.execute(delete(csp).where(selected))

    # Hardware programs no longer bound to any catalog item or product without one.
    still_bound = set(
        session.scalars(
            select(csp.hardware_program_id).where(
                csp.hardware_program_id.in_(program_ids)
            )
        )
    ) | set(
        session.scalars(
            select(UncatalogedProduct.hardware_program_id).where(
                UncatalogedProduct.hardware_program_id.in_(program_ids)
            )
        )
    )
    programs = [
        _Program(program_id, hardware_id, app_id, product_file(session, path), mfr_id)
        for program_id, hardware_id, app_id, path, mfr_id in session.execute(
            select(
                HardwareProgram.id,
                HardwareProgram.hardware_id,
                HardwareProgram.application_id,
                HardwareProgram.knxprod_path,
                Hardware.manufacturer_id,
            )
            .join(Hardware, Hardware.id == HardwareProgram.hardware_id)
            .where(HardwareProgram.id.in_(program_ids - still_bound))
        ).all()
    ]
    removed_program_ids = [p.id for p in programs]
    session.execute(
        delete(HardwareProgramCouplerCapability).where(
            HardwareProgramCouplerCapability.hardware_program_id.in_(
                removed_program_ids
            )
        )
    )
    session.execute(
        delete(HardwareProgramMediumType).where(
            HardwareProgramMediumType.hardware_program_id.in_(removed_program_ids)
        )
    )
    session.execute(
        delete(HardwareProgram).where(HardwareProgram.id.in_(removed_program_ids))
    )
    files = {p.knxprod_path for p in programs} | _delete_product_files(
        session, product_ref_id, hardware_program_id, in_use, removed_program_ids
    )

    # Hardware without programs.
    hardware_ids = {p.hardware_id for p in programs}
    removed_hardware = list(
        session.scalars(
            select(Hardware.id).where(
                Hardware.id.in_(hardware_ids),
                ~exists().where(HardwareProgram.hardware_id == Hardware.id),
            )
        )
    )
    unnamed.update(
        session.scalars(
            select(HardwareProduct.id).where(
                HardwareProduct.hardware_id.in_(removed_hardware)
            )
        )
    )
    session.execute(delete(TranslatedName).where(TranslatedName.ref_id.in_(unnamed)))
    session.execute(
        delete(HardwareProduct).where(HardwareProduct.hardware_id.in_(removed_hardware))
    )
    session.execute(delete(Hardware).where(Hardware.id.in_(removed_hardware)))

    # Applications without programs.
    app_ids = {p.application_id for p in programs if p.application_id is not None}
    removed_apps = list(
        session.scalars(
            select(Application.id).where(
                Application.id.in_(app_ids),
                ~exists().where(HardwareProgram.application_id == Application.id),
            )
        )
    )
    session.execute(delete(Application).where(Application.id.in_(removed_apps)))

    # Sections with no products and no child sections, walking up the parents.
    removed_sections: list[str] = []
    section_manufacturers: set[str] = set()
    pending = set(section_ids)
    while pending:
        next_pending: set[str] = set()
        for section_id in sorted(pending):
            section = session.execute(
                select(CatalogSection.manufacturer_id, CatalogSection.parent_id).where(
                    CatalogSection.id == section_id
                )
            ).first()
            if section is None:
                continue
            has_products = session.scalar(
                select(exists().where(csp.section_id == section_id))
            )
            has_children = session.scalar(
                select(exists().where(CatalogSection.parent_id == section_id))
            )
            if has_products or has_children:
                continue
            removed_sections.append(section_id)
            section_manufacturers.add(section.manufacturer_id)
            if section.parent_id is not None:
                next_pending.add(section.parent_id)
            session.execute(
                delete(CatalogSection).where(CatalogSection.id == section_id)
            )
        pending = next_pending

    # Manufacturers with no hardware and no sections left.
    manufacturer_ids = {
        p.manufacturer_id for p in programs if p.hardware_id in removed_hardware
    } | section_manufacturers
    removed_manufacturers = list(
        session.scalars(
            select(Manufacturer.id).where(
                Manufacturer.id.in_(manufacturer_ids),
                ~exists().where(Hardware.manufacturer_id == Manufacturer.id),
                ~exists().where(CatalogSection.manufacturer_id == Manufacturer.id),
            )
        )
    )
    session.execute(
        delete(Manufacturer).where(Manufacturer.id.in_(removed_manufacturers))
    )

    deletion = ProductDeletion(
        product_ref_id=product_ref_id,
        removed_programs=sorted(removed_program_ids),
        program_applications={p.id: p.application_id for p in programs},
        removed_applications=sorted(removed_apps),
        removed_hardware=sorted(removed_hardware),
        removed_sections=removed_sections,
        removed_manufacturers=sorted(removed_manufacturers),
        removed_files=_unused_files(session, files),
    )
    return deletion, programs


def plan_product_deletion(
    engine: Engine,
    product_ref_id: str,
    hardware_program_id: str | None = None,
    *,
    needed: Collection[str] = (),
) -> ProductDeletion | None:
    """What :func:`delete_product` would remove, without changing anything.

    Returns ``None`` when the catalog does not list ``product_ref_id``."""
    with Session(engine) as session:
        try:
            result = _delete_rows(session, product_ref_id, hardware_program_id, needed)
        finally:
            session.rollback()
    return None if result is None else result[0]


def _application_digests(
    programs: list[_Program], removed_apps: list[str]
) -> list[str]:
    """Parse-cache keys (SHA-256 of the application XML) of the removed applications."""
    from xknxeditor.prod.archive import Archive

    digests: list[str] = []
    for app_id in removed_apps:
        program = next(p for p in programs if p.application_id == app_id)
        try:
            with Archive(program.knxprod_path, require_catalog=False) as archive:
                xml = archive.get_application_xml(program.manufacturer_id, app_id)
        except Exception as exc:
            logger.debug("parse cache key not readable: %s: %s", app_id, exc)
            continue
        if xml is not None:
            digests.append(hashlib.sha256(xml).hexdigest())
    return digests


def delete_product(
    engine: Engine,
    product_ref_id: str,
    hardware_program_id: str | None = None,
    *,
    needed: Collection[str] = (),
    cache_dir: Path | None = None,
) -> ProductDeletion | None:
    """Delete one product (every catalog item with ``product_ref_id``) in a single transaction.

    With ``hardware_program_id`` only the catalog items of that hardware program, i.e. one
    application version of the product, are deleted.

    Removes what is left unreferenced: hardware programs bound to no catalog item (with their medium
    types), hardware without programs, applications without programs, empty catalog sections up the
    tree, and manufacturers with neither hardware nor sections. Only rows reached from the deleted
    product are considered, so other programs ingested without a catalog item (project product data)
    stay.

    A product that came without a catalog item is taken off the list. Its hardware program goes
    like that of a catalog item, unless it or its application program is among ``needed`` (ids of
    what the devices of the open project use): the project may be the only source of it.

    After the commit, unreferenced ``.knxprod`` archives in the catalog's store and the removed
    applications' parse-cache entries in ``cache_dir`` are deleted and the database is vacuumed.

    Returns ``None`` (and changes nothing) when the catalog does not list ``product_ref_id``."""
    with Session(engine) as session:
        result = _delete_rows(session, product_ref_id, hardware_program_id, needed)
        if result is None:
            return None
        deletion, programs = result
        # Read the cache keys before the archives are deleted.
        digests = (
            _application_digests(programs, deletion.removed_applications)
            if cache_dir is not None
            else []
        )
        session.commit()

    for path in deletion.removed_files:
        try:
            Path(path).unlink(missing_ok=True)
            unmark_project_file(Path(path))
        except OSError as exc:
            logger.warning("could not delete archive %s: %s", path, exc)
    if cache_dir is not None:
        for digest in digests:
            for entry in cache_dir.glob(f"ir_*_{digest}.pkl"):
                try:
                    entry.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning("could not delete parse cache %s: %s", entry, exc)
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
            conn.exec_driver_sql("VACUUM")
    except OperationalError as exc:
        logger.warning("catalog vacuum failed: %s", exc)
    return deletion
