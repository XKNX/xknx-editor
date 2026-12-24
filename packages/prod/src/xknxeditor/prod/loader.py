"""Load a .knxprod and index every per-file parse into a `Registry`.

Each file type has its own parser. The loader populates the registry's stores and relationship
maps from the archive and the application cache. Cross-file links stay as edges (`program_to_application`)
rather than being baked onto objects, so the registry resolves them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from xknxeditor.namespaces import parse_progress

from .application import (
    Application,
    ApplicationHeader,
    applications_from_ir,
    note_application_memory,
    parse_application_ir,
    parse_application_xml,
)
from .archive import Archive
from .catalog import parse_catalog_xml
from .errors import check_cancelled
from .hardware import parse_hardware_xml
from .master import parse_master_xml
from .parse_cache import CacheReference, PreparedApplications, fill_cache
from .registry import Registry

if TYPE_CHECKING:
    import threading

    from xknxeditor.namespaces.intermediate.application_program_t import (
        ApplicationProgram,
    )

logger = logging.getLogger(__name__)


class _ParsedShare:
    """Tells ``report`` the share (0 to 1) of ``total`` bytes of application XML parsed so far,
    never less than before."""

    def __init__(self, report: Callable[[float], None] | None, total: int) -> None:
        self._report = report
        self._total = total
        self._shown = 0.0

    def __call__(self, parsed: int) -> None:
        if self._report is None or not self._total:
            return
        share = min(1.0, parsed / self._total)
        if share > self._shown:
            self._shown = share
            self._report(share)


def _shifted(share: _ParsedShare, before: int, position: int) -> None:
    """Report ``position`` bytes into an application XML that follows ``before`` bytes."""
    share(before + position)


def _reload_program(
    source: str | bytes | Path,
    require_catalog: bool,
    manufacturer_id: str,
    xml_id: str,
    cache_dir: Path | None,
    application_id: str,
) -> ApplicationProgram:
    """The parsed program ``application_id`` of the application XML ``xml_id`` in ``source``,
    from the parse cache in ``cache_dir`` (parsed again when it is not there)."""
    with Archive(source, require_catalog=require_catalog) as archive:
        xml = archive.read_application_xml(manufacturer_id, xml_id)
    for application in parse_application_xml(xml, manufacturer_id, cache_dir=cache_dir):
        if application.id == application_id:
            return application.program
    raise LookupError(f"{xml_id} no longer holds the application {application_id}")


def _add_applications(
    registry: Registry,
    read: Callable[[], bytes],
    reference: CacheReference | None,
    member: tuple[str, str],
    cache_dir: Path | None,
    reload: Callable[[str], ApplicationProgram],
    cached_members: dict[tuple[str, str], CacheReference] | None,
    headers: tuple[ApplicationHeader, ...] | None,
) -> None:
    """Add the application programs of one application XML and their facts to ``registry``.

    With ``cache_dir`` they are added without their parsed programs: ``reload`` reads one again
    (by its id) when it is used. With ``headers``, from the worker process that parsed the XML
    into the cache entry ``reference``, nothing is loaded here."""
    manufacturer_id, app_id = member
    if headers is None or reference is None:
        hit = reference.load() if reference is not None else None
        if hit is None:
            hit = parse_application_ir(read(), cache_dir)
        applications = applications_from_ir(hit, manufacturer_id)
        if cache_dir is None or hit.path is None:
            registry.applications.update((app.id, app) for app in applications)
            return
        reference = CacheReference(hit.path, hit.version, hit.size)
        headers = tuple(
            ApplicationHeader(app.id, app.name, app.facts) for app in applications
        )
    if cached_members is not None and "/" not in app_id:
        cached_members[member] = reference
    for header in headers:
        note_application_memory(header.id, reference.memory)
        registry.applications[header.id] = Application.unloaded(
            header.id,
            header.name,
            reference.version,
            manufacturer_id,
            partial(reload, header.id),
            facts=header.facts,
        )


def load(
    source: str | bytes | Path,
    *,
    require_catalog: bool = True,
    cache_dir: Path | None = None,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    parsed_share: Callable[[float], None] | None = None,
    cached_members: dict[tuple[str, str], CacheReference] | None = None,
) -> Registry:
    """Load a .knxprod (path or bytes) into one queryable `Registry`; ids are globally unique.

    ``require_catalog`` passes through to :class:`Archive`: set it ``False`` to ingest the product
    data embedded in a ``.knxproj`` (which omits ``Catalog.xml``); the catalog section/item index is
    then simply absent for manufacturers without a ``Catalog.xml``, hardware/applications still load.
    ``cache_dir`` stores each application's parse in the parse cache (see :mod:`parse_cache`), so
    loading the application later does not parse it again. With it, the applications are parsed in
    parallel worker processes (see :func:`parse_cache.fill_cache`), and the registry's
    applications do not keep their parsed programs: each is read again from the cache when it is
    used, so a product with many large applications never holds more than one of them at a time.
    Without it, every application keeps its parsed program. Setting ``cancel`` stops the
    load between applications with :class:`~.errors.ImportCancelled`. ``progress`` hears how many
    of the archive's application programs are parsed, out of how many, after each one;
    ``parsed_share`` the share (0 to 1) of their XML parsed, while it is parsed.
    If given, ``cached_members`` receives each XML cache reference by manufacturer id and member id.
    """
    with Archive(source, require_catalog=require_catalog) as archive:
        registry = Registry(master=parse_master_xml(archive.get_master_xml()))
        application_ids = {
            m: archive.application_ids(m) for m in archive.manufacturer_ids
        }
        total = sum(len(ids) for ids in application_ids.values())
        sizes = {
            (manufacturer_id, app_id): archive.application_xml_size(
                manufacturer_id, app_id
            )
            for manufacturer_id, ids in application_ids.items()
            for app_id in ids
        }
        share = _ParsedShare(parsed_share, sum(sizes.values()))
        readers = {
            (manufacturer_id, app_id): partial(
                archive.read_application_xml, manufacturer_id, app_id
            )
            for manufacturer_id, ids in sorted(application_ids.items())
            for app_id in ids
        }
        prepared = (
            fill_cache(
                [(sizes[key], read) for key, read in readers.items()],
                cache_dir,
                cancel=cancel,
                progress=progress,
                parsed_bytes=share if parsed_share is not None else None,
            )
            if cache_dir is not None
            else PreparedApplications()
        )
        worker_members = {
            key: prepared.worker_parsed[reference.path]
            for key, read in readers.items()
            if (reference := prepared.references.get(read)) is not None
            and reference.path in prepared.worker_parsed
        }
        parsed = len(worker_members)
        added = sum(sizes[key] for key in worker_members)

        for manufacturer_id in sorted(archive.manufacturer_ids):
            # A manufacturer without Hardware.xml only contributes application programs.
            hardware_count = program_count = 0
            if archive.has_hardware(manufacturer_id):
                doc = parse_hardware_xml(archive.get_hardware_xml(manufacturer_id))
                registry.hardware.update(doc.hardware)
                registry.products.update(doc.products)
                registry.programs.update(doc.programs)
                registry.hardware_to_product.update(doc.hardware_to_product)
                registry.hardware_to_program.update(doc.hardware_to_program)
                registry.manufacturer_to_hardware[manufacturer_id] = list(doc.hardware)
                hardware_count, program_count = len(doc.hardware), len(doc.programs)
            else:
                registry.manufacturer_to_hardware[manufacturer_id] = []

            apps_before = len(registry.applications)
            # One application XML at a time: read, parse, keep what is needed, drop the rest
            # before the next one.
            for app_id in application_ids[manufacturer_id]:
                check_cancelled(cancel)
                member = manufacturer_id, app_id
                read = readers[member]
                in_process = member not in worker_members
                progress_context = (
                    parse_progress(partial(_shifted, share, added))
                    if in_process
                    else nullcontext()
                )
                with progress_context:
                    _add_applications(
                        registry,
                        partial(prepared.read, read),
                        prepared.references.get(read),
                        member,
                        cache_dir,
                        partial(
                            _reload_program,
                            source,
                            require_catalog,
                            manufacturer_id,
                            app_id,
                            cache_dir,
                        ),
                        cached_members,
                        worker_members.get(member),
                    )
                if in_process:
                    added += sizes[member]
                    share(added)
                    parsed += 1
                    if progress is not None:
                        progress(parsed, total)

            has_catalog = archive.has_catalog(manufacturer_id)
            if has_catalog:
                cat = parse_catalog_xml(archive.get_catalog_xml(manufacturer_id))
                registry.catalog_sections.update(cat.sections)
                registry.catalog_items.update(cat.items)
                registry.section_to_subsection.update(cat.section_to_subsection)
                registry.section_to_item.update(cat.section_to_item)
                registry.manufacturer_to_section[manufacturer_id] = list(cat.sections)
            logger.debug(
                "loaded manufacturer %s: %d hardware, %d programs, %d applications, catalog=%s",
                manufacturer_id,
                hardware_count,
                program_count,
                len(registry.applications) - apps_before,
                "yes" if has_catalog else "absent (project-embedded)",
            )

        # add program to application edges after all apps are indexed
        for program_id, program in registry.programs.items():
            app_ids = [
                a for a in program.application_ref_ids if a in registry.applications
            ]
            if app_ids:
                registry.program_to_application[program_id] = app_ids

    logger.debug(
        "archive loaded: %d manufacturers, %d hardware, %d programs, %d applications, "
        "%d catalog items (require_catalog=%s)",
        len(archive.manufacturer_ids),
        len(registry.hardware),
        len(registry.programs),
        len(registry.applications),
        len(registry.catalog_items),
        require_catalog,
    )
    return registry
