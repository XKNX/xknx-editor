"""Exporting a local product as a ``.knxprod``, for the catalog window and MCP alike."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.plugins.catalog.messages import S

if TYPE_CHECKING:
    from collections.abc import Sequence, Set

    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.catalog import ProductSummary

Version = tuple[str, str]
"""A product version: its ``product_ref_id`` and its ``hardware2program_ref_id``."""


class ExportRefused(Exception):
    """The product cannot be exported; the message is the reason the user is told."""

    def __init__(self, reason: str, held: frozenset[Version] = frozenset()) -> None:
        super().__init__(reason)
        # The versions the stored files hold instead.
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
    ``.knxprod``: the archive the catalog has them from, with only the manufacturer of the hardware
    and that of its application program, never a project it came with.

    Variants (e.g. colors) can come in a product file each. When no file has all of ``products``,
    the others are added to the file of the program (or, when that has none of them, to that of
    the first one), whose application program counts, as in the catalog. Its folder is signed anew
    then, with the key the export of a project signs with.

    Raises :class:`ExportRefused` when the file of one of ``products`` is missing or comes from a
    project without a catalog, and :class:`OSError` or
    :class:`~xknxeditor.prod.errors.ArchiveError` when none can be made."""
    from xknxeditor.catalog.core.archive_versions import archive_versions
    from xknxeditor.catalog.core.product_members import NoCatalogError

    names = {p.product_ref_id: p.name or p.product_ref_id for p in products}
    program_source = catalog.get_program_source(program)
    # Per product file, that of the program first: a product it has.
    files: dict[str, str] = {}
    for product in sorted(names):
        source = catalog.get_product_source(product, program)
        if source is None:
            raise ExportRefused(
                S.EXPORT_KNXPROD_UNAVAILABLE.format(name=names[product])
            )
        files.setdefault(source[0], product)
    exports: list[ProductExport] = []
    for path in sorted(files, key=lambda path: (path,) != (program_source or ())[:1]):
        name = names[files[path]]
        try:
            data = catalog.product_archive(program, files[path])
        except NoCatalogError as exc:
            raise ExportRefused(S.EXPORT_KNXPROD_NO_CATALOG.format(name=name)) from exc
        if data is None:
            raise ExportRefused(S.EXPORT_KNXPROD_UNAVAILABLE.format(name=name))
        exports.append(ProductExport(data, archive_versions(data).versions))
    held = frozenset[Version]().union(*(export.versions for export in exports))
    asked = {(product, program) for product in names}
    for product, name in names.items():
        if (product, program) not in held:
            raise ExportRefused(S.EXPORT_KNXPROD_UNAVAILABLE.format(name=name), held)
    for export in exports:
        if asked <= export.versions:
            return export
    data = _joined(exports, asked)
    return ProductExport(data, archive_versions(data).versions)


def _joined(exports: Sequence[ProductExport], asked: Set[Version]) -> bytes:
    """The first of ``exports`` with those of ``asked`` it lacks, from the others."""
    from xknxeditor.proj.core._dll_signer import sign_member_map
    from xknxeditor.proj.core.knxproj_signing import audit_and_sign_folders
    from xknxeditor.proj.core.manufacturer_xml import (
        manufacturer_id,
        merge_members,
        product_entry,
    )
    from xknxeditor.proj.core.product_data import unzip_members, zip_members

    members = unzip_members(exports[0].data)
    has = set(exports[0].versions)
    changed: set[str] = set()
    for export in exports[1:]:
        source = unzip_members(export.data)
        for product, program in sorted((export.versions & asked) - has):
            folder = f"{manufacturer_id(product)}/"
            own = source.select(name for name in source if name.startswith(folder))
            members = merge_members(members, product_entry(own, product, program))
            has.add((product, program))
            changed.add(folder)
    # Only these: the signature of another manufacturer's folder still fits.
    for folder in sorted(changed):
        signed = members.select(name for name in members if name.startswith(folder))
        sign_member_map(signed)
        audit_and_sign_folders(signed)
        members.put(name := f"{folder[:-1]}.signature", signed.held(name))
    return zip_members(members)
