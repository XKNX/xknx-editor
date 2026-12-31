"""Load a .knxprod and index every per-file parse into a `Registry`.

Each file type has its own parser. The loader populates the registry's stores and relationship
maps from the archive and the application cache. Cross-file links stay as edges (`program_to_application`)
rather than being baked onto objects, so the registry resolves them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING

from xknxeditor.namespaces import detect_version, parse_progress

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
from .errors import ImportCancelled, check_cancelled
from .hardware import parse_hardware_xml
from .master import parse_master_xml
from .parse_cache import (
    CacheReference,
    PreparedApplications,
    fill_cache,
    parse_workers,
)
from .registry import Registry

if TYPE_CHECKING:
    import threading

    from xknxeditor.namespaces.intermediate.application_program_t import (
        ApplicationProgram,
    )

logger = logging.getLogger(__name__)

# A manufacturer id and the id of one of its application XMLs.
type _Member = tuple[str, str]
# The application XMLs helper processes parsed into the cache: the entry of each and the headers
# of its programs, so that neither has to be read for them.
type ParsedMembers = dict[_Member, tuple[CacheReference, tuple[ApplicationHeader, ...]]]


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


def _is_unreadable(error: BaseException | None) -> bool:
    """Whether ``error`` comes from the application XML that was read: not from a cancelled import,
    too little memory, or the disk, which say nothing about the XML."""
    while error is not None:
        if isinstance(error, (ImportCancelled, MemoryError, OSError)):
            return False
        error = error.__cause__ or error.__context__
    return True


def _can_be_opened(read: Callable[[], bytes]) -> bool:
    """Whether :func:`fill_cache` can look at the application XML ``read`` returns."""
    try:
        detect_version(read())
    except Exception as exc:
        if not _is_unreadable(exc):
            raise
        return False
    return True


def _application_members(
    archive: Archive,
) -> tuple[dict[_Member, int], dict[_Member, Callable[[], bytes]]]:
    """The size and a function that reads it, for each application XML of ``archive``."""
    sizes: dict[_Member, int] = {}
    readers: dict[_Member, Callable[[], bytes]] = {}
    for manufacturer_id in sorted(archive.manufacturer_ids):
        for app_id in archive.application_ids(manufacturer_id):
            member = manufacturer_id, app_id
            sizes[member] = archive.application_xml_size(manufacturer_id, app_id)
            readers[member] = partial(
                archive.read_application_xml, manufacturer_id, app_id
            )
    return sizes, readers


def _parsed_by_workers(
    readers: dict[_Member, Callable[[], bytes]], prepared: PreparedApplications
) -> ParsedMembers:
    return {
        member: (reference, prepared.worker_parsed[reference.path])
        for member, read in readers.items()
        if (reference := prepared.references.get(read)) is not None
        and reference.path in prepared.worker_parsed
    }


def parse_ahead(
    source: str | bytes | Path,
    cache_dir: Path,
    *,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    parsed_share: Callable[[float], None] | None = None,
) -> ParsedMembers:
    """Parse the application XMLs of ``source`` into the cache in helper processes, before
    :func:`load` gets the result as ``parsed``: the caller does something else meanwhile. Nothing
    is parsed when they do not need helper processes, as it would only take turns with the caller
    then. A helper process that fails is no warning yet: :func:`load` parses what it left, and tells
    when that fails too. The other arguments are those of :func:`load`."""
    with Archive(source, require_catalog=False) as archive:
        sizes, readers = _application_members(archive)
        share = _ParsedShare(parsed_share, sum(sizes.values()))
        prepared = fill_cache(
            [(sizes[member], read) for member, read in readers.items()],
            cache_dir,
            cancel=cancel,
            progress=progress,
            parsed_bytes=share if parsed_share is not None else None,
            failure_level=logging.DEBUG,
        )
        return _parsed_by_workers(readers, prepared)


@dataclass(frozen=True)
class ArchiveApplications:
    """The application XMLs of one product archive for :func:`parse_archives_ahead`: their sizes
    in bytes, and how to open the archive. It is not kept open or in memory."""

    sizes: dict[_Member, int]
    open: Callable[[], Archive]

    @property
    def size(self) -> int:
        return sum(self.sizes.values())

    def read(self, member: _Member) -> bytes:
        with self.open() as archive:
            return archive.read_application_xml(*member)


def archive_applications(
    open_archive: Callable[[], Archive], known: Callable[[str], bool]
) -> ArchiveApplications:
    """The application XMLs of the archive ``open_archive`` opens, without reading them, but those
    ``known`` says yes to (by their id)."""
    with open_archive() as archive:
        sizes, _readers = _application_members(archive)
    return ArchiveApplications(
        {member: size for member, size in sizes.items() if not known(member[1])},
        open_archive,
    )


def parse_archives_ahead(
    archives: Sequence[ArchiveApplications],
    cache_dir: Path,
    *,
    cancel: threading.Event | None = None,
    parsed_share: Callable[[float], None] | None = None,
) -> list[ParsedMembers]:
    """Parse the application XMLs of several archives at the same time into the cache, for
    :func:`load` to get the result of each archive as ``parsed``. Nothing is parsed when it takes
    less than two helper processes (little XML, one core, little free memory): :func:`load` parses
    one after the other then, as it does with an XML that cannot be read or parsed here. At most
    the XMLs of all ``archives`` are unpacked at one time. ``parsed_share`` hears the share (0 to
    1) of all XMLs parsed, and 1 at the end."""
    sizes = [size for archive in archives for size in archive.sizes.values()]
    if parse_workers(sizes) < 2:
        return [{} for _ in archives]
    readers = [
        {member: partial(archive.read, member) for member in archive.sizes}
        for archive in archives
    ]
    share = _ParsedShare(parsed_share, sum(sizes))
    prepared = fill_cache(
        [
            (archive.sizes[member], read)
            for archive, of_archive in zip(archives, readers, strict=True)
            for member, read in of_archive.items()
        ],
        cache_dir,
        cancel=cancel,
        parsed_bytes=share if parsed_share is not None else None,
        failure_level=logging.DEBUG,
        skip_failed=True,
    )
    share(sum(sizes))
    return [_parsed_by_workers(of_archive, prepared) for of_archive in readers]


def load(
    source: str | bytes | Path,
    *,
    require_catalog: bool = True,
    cache_dir: Path | None = None,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
    parsed_share: Callable[[float], None] | None = None,
    cached_members: dict[tuple[str, str], CacheReference] | None = None,
    parsed: ParsedMembers | None = None,
    unreadable: Callable[[str, Exception], None] | None = None,
) -> Registry:
    """Load a .knxprod (path or bytes) into one queryable `Registry`; ids are globally unique.

    ``require_catalog`` passes through to :class:`Archive`: set it ``False`` to ingest the product
    data embedded in a ``.knxproj`` (which omits ``Catalog.xml``); the catalog section/item index is
    then simply absent for manufacturers without a ``Catalog.xml``, hardware/applications still load.
    ``cache_dir`` caches the parsed master data and applications (see :mod:`parse_cache`) for
    reuse across loads. With it, the applications are parsed in
    parallel worker processes (see :func:`parse_cache.fill_cache`), and the registry's
    applications do not keep their parsed programs: each is read again from the cache when it is
    used, so a product with many large applications never holds more than one of them at a time.
    Without it, every application keeps its parsed program. Setting ``cancel`` stops the
    load between applications with :class:`~.errors.ImportCancelled`. ``progress`` hears how many
    of the archive's application programs are parsed, out of how many, after each one;
    ``parsed_share`` the share (0 to 1) of their XML parsed, while it is parsed.
    If given, ``cached_members`` receives each XML cache reference by manufacturer id and member id.
    ``parsed`` is what :func:`parse_ahead` or :func:`parse_archives_ahead` parsed of the same
    archive into the same cache.
    An application XML that cannot be read ends the load with its error. With ``unreadable`` it is
    left out instead, and ``unreadable`` hears its id and the error; a cancelled load, too little
    memory and errors of the disk still end it.
    """
    with Archive(source, require_catalog=require_catalog) as archive:
        registry = Registry(
            master=parse_master_xml(archive.get_master_xml(), cache_dir)
        )
        application_ids = {
            m: archive.application_ids(m) for m in archive.manufacturer_ids
        }
        sizes, readers = _application_members(archive)
        total = len(sizes)
        share = _ParsedShare(parsed_share, sum(sizes.values()))
        worker_members: ParsedMembers = {
            member: known
            for member, known in (parsed or {}).items()
            if sizes.get(member) == known[0].size  # else of a file replaced meanwhile
        }
        ahead = len(worker_members)
        ahead_bytes = sum(sizes[member] for member in worker_members)
        left = {m: read for m, read in readers.items() if m not in worker_members}

        def count(done: int, _of: int) -> None:
            if progress is not None:
                progress(ahead + done, total)

        def prepare() -> PreparedApplications:
            if cache_dir is None:
                return PreparedApplications()
            return fill_cache(
                [(sizes[member], read) for member, read in left.items()],
                cache_dir,
                cancel=cancel,
                progress=count,
                parsed_bytes=partial(_shifted, share, ahead_bytes)
                if parsed_share is not None
                else None,
            )

        try:
            prepared = prepare()
        except Exception as exc:
            if unreadable is None or not _is_unreadable(exc):
                raise
            # One that cannot even be opened: the others are prepared without it. It fails again
            # below, where it is left out.
            left = {m: read for m, read in left.items() if _can_be_opened(read)}
            prepared = prepare()
        worker_members |= _parsed_by_workers(left, prepared)
        done = len(worker_members)
        added = sum(sizes[member] for member in worker_members)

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
                by_worker = worker_members.get(member)
                progress_context = (
                    parse_progress(partial(_shifted, share, added))
                    if by_worker is None
                    else nullcontext()
                )
                try:
                    with progress_context:
                        _add_applications(
                            registry,
                            partial(prepared.read, read),
                            prepared.references.get(read)
                            if by_worker is None
                            else by_worker[0],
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
                            None if by_worker is None else by_worker[1],
                        )
                except Exception as exc:
                    if unreadable is None or not _is_unreadable(exc):
                        raise
                    unreadable(app_id, exc)
                if by_worker is None:
                    added += sizes[member]
                    share(added)
                    done += 1
                    if progress is not None:
                        progress(done, total)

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
