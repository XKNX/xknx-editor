"""Reads the application programs of several product files at the same time, before the files are
imported one after the other.

Reading them is nearly all of the work of an import. Helper processes put them into the parse cache
for a group of files, then the caller imports the files of the group in their order and finds them
there. Only ``.knxprod`` files are read ahead: what has to be converted first (a product database,
an OpenKNX release, a KNX product XML) is read by its import."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from xknxeditor.prod.archive import Archive
from xknxeditor.prod.errors import ImportCancelled
from xknxeditor.prod.loader import (
    ArchiveApplications,
    ParsedMembers,
    archive_applications,
    parse_archives_ahead,
)

if TYPE_CHECKING:
    import threading

    from xknxeditor.app.plugins.catalog.product_files import ProductFile
    from xknxeditor.catalog import CatalogService

logger = logging.getLogger(__name__)

# The unpacked application XML of the files read at the same time, in bytes. As much as keeps ten
# helper processes busy for a few seconds, so that starting them for each group does not count.
MAX_GROUP_BYTES = 256_000_000


@dataclass(frozen=True)
class ListedFile:
    """A file to import; with ``error`` one that could not be looked into."""

    file: ProductFile
    error: Exception | None = None


def read_ahead(
    files: Iterable[ListedFile],
    catalog: CatalogService,
    *,
    cancel: threading.Event,
    parsed_share: Callable[[float], None] | None = None,
) -> Iterator[tuple[ListedFile, ParsedMembers]]:
    """Each of ``files`` in its order, with what was parsed of it ahead: nothing when the catalog
    has its application programs already, or when helper processes would not help. It is read in
    groups of at most :data:`MAX_GROUP_BYTES` (a larger file is a group of its own, which its
    import reads). ``parsed_share`` hears the share (0 to 1) parsed of a group. Ends early when
    ``cancel`` is set."""
    group: list[tuple[ListedFile, ArchiveApplications]] = []
    size = 0
    for listed in files:
        applications = _applications(listed, catalog)
        if group and size + applications.size > MAX_GROUP_BYTES:
            yield from _parsed(group, catalog, cancel, parsed_share)
            group, size = [], 0
        group.append((listed, applications))
        size += applications.size
    yield from _parsed(group, catalog, cancel, parsed_share)


def _applications(listed: ListedFile, catalog: CatalogService) -> ArchiveApplications:
    """The application programs to read ahead of a file: none of one that cannot be read, for its
    import to tell why."""
    file = listed.file

    def open_archive() -> Archive:
        whole = file.source if not file.in_zip else None
        return Archive(whole if isinstance(whole, Path) else file.read_bytes())

    if listed.error is None:
        try:
            return archive_applications(open_archive, catalog.has_application)
        except Exception as e:
            logger.debug("not read ahead: %s", e)
    return ArchiveApplications({}, open_archive)


def _parsed(
    group: list[tuple[ListedFile, ArchiveApplications]],
    catalog: CatalogService,
    cancel: threading.Event,
    parsed_share: Callable[[float], None] | None,
) -> Iterator[tuple[ListedFile, ParsedMembers]]:
    if cancel.is_set():
        return
    parsed: list[ParsedMembers] = [{} for _ in group]
    # One file alone is read by its import, which also uses helper processes for it.
    if sum(1 for _, applications in group if applications.sizes) > 1:
        try:
            parsed = parse_archives_ahead(
                [applications for _, applications in group],
                catalog.parse_cache_dir,
                cancel=cancel,
                parsed_share=parsed_share,
            )
        except ImportCancelled:
            return
        except Exception as e:
            # The imports read the files themselves, and tell what is wrong.
            logger.warning("product files not read at the same time: %s", e)
    for (listed, _), of_file in zip(group, parsed, strict=True):
        if cancel.is_set():
            return
        yield listed, of_file
