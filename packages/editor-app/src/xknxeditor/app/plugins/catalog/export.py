"""Exporting a local product as a ``.knxprod``, for the catalog window and MCP alike."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.catalog.messages import S

if TYPE_CHECKING:
    from collections.abc import Sequence

    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.catalog import ProductSummary

Version = tuple[str, str]
"""A product version: its ``product_ref_id`` and its ``hardware2program_ref_id``."""


class ExportRefused(Exception):
    """The product cannot be exported; the message is the reason the user is told."""

    def __init__(self, reason: str, held: frozenset[Version] = frozenset()) -> None:
        super().__init__(reason)
        # The versions the stored file holds instead.
        self.held = held


@dataclass(frozen=True)
class ProductExport:
    """A product file, and the product versions it holds."""

    data: bytes
    versions: frozenset[Version]


def export_products(
    catalog: CatalogService, program: str, products: Sequence[ProductSummary]
) -> ProductExport:
    """The product data of ``products``, all of the hardware program ``program``, as a
    ``.knxprod``: the archive the catalog reads the program from, with only the manufacturer of
    its hardware and that of its application program, never a project it came with.

    Raises :class:`ExportRefused` when that archive lacks one of ``products`` (those that share a
    program are read from the file of the first one) or comes from a project without a catalog,
    and :class:`OSError` or :class:`~xknxeditor.prod.errors.ArchiveError` when none can be made."""
    from xknxeditor.catalog.core.archive_versions import archive_versions
    from xknxeditor.catalog.core.product_members import NoCatalogError

    names = {p.product_ref_id: p.name or p.product_ref_id for p in products}
    name = next(iter(names.values()), program)
    try:
        data = catalog.product_archive(program)
    except NoCatalogError as exc:
        raise ExportRefused(S.EXPORT_KNXPROD_NO_CATALOG.format(name=name)) from exc
    if data is None:
        raise ExportRefused(S.EXPORT_KNXPROD_UNAVAILABLE.format(name=name))
    versions = archive_versions(data).versions
    for product, name in names.items():
        if (product, program) not in versions:
            raise ExportRefused(
                S.EXPORT_KNXPROD_UNAVAILABLE.format(name=name), versions
            )
    return ProductExport(data, versions)
