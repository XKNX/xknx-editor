"""App-first queries: flat application listings and XML/detail resolution by program or app id."""

from __future__ import annotations

import logging
import os
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree.ElementTree import iterparse

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from xknxeditor.catalog.core.stored_files import product_file, stored_name
from xknxeditor.catalog.models import (
    Application,
    Hardware,
    HardwareProgram,
    Manufacturer,
)
from xknxeditor.prod.archive import Archive
from xknxeditor.prod.errors import ArchiveError
from xknxeditor.prod.registry import ApplicationFacts

if TYPE_CHECKING:
    from os import stat_result

    from xknxeditor.prod import Application as ProductApplication

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ApplicationSummary:
    """Application plus its shipping manufacturer, for app-first browsing."""

    application_id: str
    name: str
    manufacturer_id: str
    manufacturer_name: str | None


def list_applications(db: Session) -> list[ApplicationSummary]:
    """All applications joined to their manufacturer through hardware programs."""
    rows = db.execute(
        select(Application.id, Application.name, Manufacturer.id, Manufacturer.name)
        .join(HardwareProgram, HardwareProgram.application_id == Application.id)
        .join(Hardware, Hardware.id == HardwareProgram.hardware_id)
        .join(Manufacturer, Manufacturer.id == Hardware.manufacturer_id)
        .distinct()
    ).all()
    return [
        ApplicationSummary(
            application_id=app_id,
            name=name,
            manufacturer_id=mfr_id,
            manufacturer_name=mfr_name,
        )
        for app_id, name, mfr_id, mfr_name in rows
    ]


def get_application_xml(db: Session, program_id: str) -> tuple[bytes, str] | None:
    """Extract application XML from the program's .knxprod archive.

    Returns ``(xml_bytes, manufacturer_id)`` or ``None`` when the program,
    application, or XML entry is missing.
    """
    program = db.scalars(
        select(HardwareProgram)
        .options(selectinload(HardwareProgram.hardware))
        .where(HardwareProgram.id == program_id)
    ).first()
    if not program or not program.application_id:
        return None

    manufacturer_id = program.hardware.manufacturer_id
    # Reads only the application XML, never Catalog.xml, so tolerate archives that omit it
    # (product data embedded in a .knxproj — see upload_knxprod require_catalog).
    archive = Archive(product_file(db, program.knxprod_path), require_catalog=False)
    with archive:
        xml_bytes = archive.get_application_xml(manufacturer_id, program.application_id)
        if xml_bytes is None:
            logger.debug(
                "application XML not in archive: program=%s app=%s archive=%s",
                program_id,
                program.application_id,
                program.knxprod_path,
            )
            return None
        return xml_bytes, manufacturer_id


def _application_attributes(db: Session, program_id: str) -> dict[str, str] | None:
    """The attributes of the ``ApplicationProgram`` element a program loads, read without
    parsing the rest of its XML (nor unpacking it: the element is at its beginning); ``None``
    when unknown."""
    program = db.scalars(
        select(HardwareProgram)
        .options(selectinload(HardwareProgram.hardware))
        .where(HardwareProgram.id == program_id)
    ).first()
    return _read_application_attributes(db, program) if program else None


def _read_application_attributes(
    db: Session, program: HardwareProgram
) -> dict[str, str] | None:
    if not program.application_id:
        return None
    path = product_file(db, program.knxprod_path)
    with Archive(path, require_catalog=False) as archive:
        stream = archive.open_application_xml(
            program.hardware.manufacturer_id, program.application_id
        )
        if stream is None:
            return None
        with stream:
            for _, element in iterparse(stream, events=("start",)):
                if element.tag.rsplit("}", 1)[-1] == "ApplicationProgram":
                    return dict(element.attrib)
    return None


def get_replaces_versions(db: Session, program_id: str) -> list[int]:
    """The ``ReplacesVersions`` of the application a program loads (empty when unknown)."""
    attributes = _application_attributes(db, program_id) or {}
    return [int(v) for v in attributes.get("ReplacesVersions", "").split()]


def get_ip_config(db: Session, program_id: str) -> str | None:
    """Who sets the IP configuration of the device the program loads (``IPConfig``): "Tool"
    (the default) or "Custom" (the application itself); ``None`` when unknown."""
    attributes = _application_attributes(db, program_id)
    return None if attributes is None else attributes.get("IPConfig", "Tool")


def get_application_detail(
    db: Session,
    program_id: str,
    language: str | None = None,
    cache_dir: Path | None = None,
) -> ProductApplication | None:
    """Parse and return the full application IR for a hardware program.

    Returns ``None`` when the program, application link, product file, or archive
    entry is absent. ``language`` selects label locale; ``cache_dir`` enables on-disk
    caching of the expensive parse.
    """
    program = db.scalars(
        select(HardwareProgram)
        .options(selectinload(HardwareProgram.hardware))
        .where(HardwareProgram.id == program_id)
    ).first()
    if not program or not program.application_id:
        return None

    manufacturer_id = program.hardware.manufacturer_id
    knxprod_path = product_file(db, program.knxprod_path)
    application_id = program.application_id
    if not os.path.exists(knxprod_path):
        # As good as not in the catalog: importing the product again brings it back.
        logger.warning("product file of %s is missing: %s", program_id, knxprod_path)
        return None
    app = _load_application(
        knxprod_path,
        manufacturer_id,
        application_id,
        language,
        cache_dir,
        reserve=True,
    )
    if app is not None:

        def reload() -> ProductApplication:
            again = _load_application(
                knxprod_path, manufacturer_id, application_id, language, cache_dir
            )
            if again is None:
                raise LookupError(
                    f"application {application_id} is no longer available"
                )
            return again

        app.set_reloader(reload)
    return app


def get_second_application_detail(
    db: Session,
    program_id: str,
    language: str | None = None,
    cache_dir: Path | None = None,
) -> ProductApplication | None:
    """The second application program of a hardware program (its PEI program, the second
    ``ApplicationProgramRef``), parsed; ``None`` when it has none or it is not in the archive."""
    program = db.scalars(
        select(HardwareProgram)
        .options(selectinload(HardwareProgram.hardware))
        .where(HardwareProgram.id == program_id)
    ).first()
    if not program:
        return None
    from xknxeditor.prod.hardware import parse_hardware_xml

    manufacturer_id = program.hardware.manufacturer_id
    knxprod_path = product_file(db, program.knxprod_path)
    try:
        with Archive(knxprod_path, require_catalog=False) as archive:
            hardware = parse_hardware_xml(archive.get_hardware_xml(manufacturer_id))
    except (ArchiveError, OSError, KeyError, ValueError) as exc:
        logger.debug("hardware of %s not readable: %s", program_id, exc)
        return None
    found = hardware.programs.get(program_id)
    if found is None or len(found.application_ref_ids) < 2:
        return None
    return _load_application(
        knxprod_path,
        manufacturer_id,
        found.application_ref_ids[1],
        language,
        cache_dir,
    )


def archive_application_source(
    path: Path, stat: stat_result, manufacturer_id: str, application_id: str
) -> str:
    """The source identity of one archive member at a particular size and modification time."""
    member = (
        application_id
        if application_id.startswith(f"{manufacturer_id}_")
        else f"{manufacturer_id}/{application_id}"
    )
    return f"{path}|{stat.st_size}|{stat.st_mtime_ns}|{member}"


def _load_application(
    knxprod_path: str,
    manufacturer_id: str,
    application_id: str,
    language: str | None,
    cache_dir: Path | None,
    *,
    reserve: bool = False,
) -> ProductApplication | None:
    from xknxeditor.prod import parse_application_xml
    from xknxeditor.prod.application import (
        ApplicationSource,
        cached_applications,
        note_application_memory,
        reserve_application_memory,
    )
    from xknxeditor.prod.parse_cache import estimated_memory

    # A stored product file and an application in it: another content of the file has another
    # size or time (the catalog names its files by their content as well).
    try:
        path = Path(knxprod_path)
        source = archive_application_source(
            path, path.stat(), manufacturer_id, application_id
        )
    except OSError:
        source = None
    origin = (
        ApplicationSource(Path(knxprod_path).stem, language, cache_dir)
        if cache_dir is not None
        else None
    )
    # Only the application XML is needed (not Catalog.xml), so tolerate project-embedded archives.
    with ExitStack() as stack:
        reserved = False

        def make_room(memory: int) -> None:
            nonlocal reserved
            if reserve and not reserved:
                stack.enter_context(
                    reserve_application_memory(application_id, memory=memory)
                )
                reserved = True
            else:
                # A wrapper resolving this program already has a reservation.
                note_application_memory(application_id, memory)

        if source is not None:
            cached = cached_applications(
                source, manufacturer_id, language, cache_dir, before_load=make_room
            )
            found = next((a for a in cached or () if a.id == application_id), None)
            if found is not None:
                found.source = origin
                return found
        with Archive(knxprod_path, require_catalog=False) as archive:
            if application_id in archive.application_ids(manufacturer_id):
                make_room(
                    estimated_memory(
                        archive.application_xml_size(manufacturer_id, application_id)
                    )
                )
            xml_bytes = archive.get_application_xml(manufacturer_id, application_id)
        if xml_bytes is None:
            logger.debug(
                "application XML not in archive: app=%s manufacturer=%s archive=%s",
                application_id,
                manufacturer_id,
                knxprod_path,
            )
            return None
        apps = parse_application_xml(
            xml_bytes, manufacturer_id, language, cache_dir=cache_dir, source=source
        )
        found = next((a for a in apps if a.id == application_id), None)
        if found is not None:
            found.source = origin
        return found


def get_application_detail_by_id(
    db: Session,
    application_id: str,
    language: str | None = None,
    cache_dir: Path | None = None,
) -> ProductApplication | None:
    """Resolve an application id to its parsed IR via any referencing hardware program.

    ``language`` (e.g. "de-DE" or "de") localizes labels when the archive carries
    that locale. Returns ``None`` when no program references the id.
    """
    program = _application_program(db, application_id)
    if program is None:
        return None
    return get_application_detail(db, program.id, language, cache_dir)


def _application_program(db: Session, application_id: str) -> HardwareProgram | None:
    """The hardware program an application id is resolved through (the same one every time)."""
    return db.scalars(
        select(HardwareProgram)
        .where(HardwareProgram.application_id == application_id)
        .order_by(HardwareProgram.id)
        .limit(1)
    ).first()


def has_application_file(db: Session, application_id: str) -> bool:
    """Whether the product file an application id is resolved from is there (not opened)."""
    program = _application_program(db, application_id)
    return program is not None and os.path.exists(
        product_file(db, program.knxprod_path)
    )


def get_application_facts(db: Session, application_id: str) -> ApplicationFacts | None:
    """Read the stored application's header using its catalog row and XML start tag."""
    program = _application_program(db, application_id)
    row = db.get(Application, application_id)
    if program is None or row is None:
        return None
    attributes = _read_application_attributes(db, program)
    if attributes is None or attributes.get("Id") != application_id:
        return None
    return ApplicationFacts(
        application_number=(
            row.application_number
            if row.application_number is not None
            else int(attributes["ApplicationNumber"])
        ),
        application_version=(
            row.application_version
            if row.application_version is not None
            else int(attributes["ApplicationVersion"])
        ),
        mask_version=row.mask_version or attributes["MaskVersion"],
        is_secure_enabled=(
            row.is_secure_enabled
            if row.is_secure_enabled is not None
            else attributes.get("IsSecureEnabled", "false").strip() in ("true", "1")
        ),
        additional_addresses_count=int(attributes.get("AdditionalAddressesCount", "0")),
        replaces_versions=tuple(
            map(int, attributes.get("ReplacesVersions", "").split())
        ),
        context_help_file=attributes.get("ContextHelpFile"),
        icon_file=attributes.get("IconFile"),
        max_security_group_key_table_entries=int(
            attributes.get("MaxSecurityGroupKeyTableEntries", "0")
        ),
        max_security_individual_address_entries=int(
            attributes.get("MaxSecurityIndividualAddressEntries", "0")
        ),
    )


def load_application(
    db: Session,
    application_id: str,
    language: str | None = None,
    cache_dir: Path | None = None,
) -> ProductApplication:
    """Parse ``application_id`` (as :func:`get_application_detail_by_id` resolves it), with its
    evaluation tree when the parse cache keeps it, without keeping it among the applications held
    in memory; raises :class:`LookupError` when it cannot be loaded."""
    program = _application_program(db, application_id)
    if program is None:
        raise LookupError(f"application {application_id} is not in the catalog")
    app = _load_application(
        product_file(db, program.knxprod_path),
        program.hardware.manufacturer_id,
        application_id,
        language,
        cache_dir,
    )
    if app is None:
        raise LookupError(f"application {application_id} could not be loaded")
    return app


def get_application_source(db: Session, application_id: str) -> str | None:
    """What the application of ``application_id`` is read from: the stored product file (named by
    its content hash) and the application id. ``None`` when no program references the id."""
    program = _application_program(db, application_id)
    if program is None:
        return None
    return f"{stored_name(program.knxprod_path)}|{application_id}"
