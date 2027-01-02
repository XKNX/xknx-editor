"""Collect the manufacturer archive members a ``.knxproj`` export needs to bundle.

The project supplies its stored product data. The GUI obtains any missing members from
the devices' original ``.knxprod`` files in the catalog. It merges shared manufacturer
files and chooses a ``knx_master.xml`` from the archives of all devices.

The original ``.knxprod`` files must still exist at the paths the catalog recorded; refs that can't
be resolved are reported in :attr:`ManufacturerBundle.skipped_refs` and simply left out.
"""

from __future__ import annotations

import lzma
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from xknxeditor.proj.core.manufacturer_xml import (
    DeviceProduct,
    defined_products,
    is_manufacturer_file,
    manufacturer_id,
    merge_manufacturer_xml,
    merge_members,
    product_entry,
    sort_manufacturer_xml,
)
from xknxeditor.proj.core.packed_members import PackedMembers, read_packed
from xknxeditor.proj.core.product_prune import read_product_subset

if TYPE_CHECKING:
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService


# What reading a damaged product file raises. A RuntimeError stands for an encrypted member, a
# NotImplementedError for an unknown compression.
_UNREADABLE = (
    OSError,
    zipfile.BadZipFile,
    zlib.error,
    lzma.LZMAError,
    EOFError,
    ET.ParseError,
    RuntimeError,
)


@dataclass
class ManufacturerBundle:
    """Result of :func:`collect_manufacturer_bundle`."""

    extra_files: PackedMembers = field(default_factory=PackedMembers)
    master_xml: bytes | None = None
    resolved_manufacturers: set[str] = field(default_factory=set[str])
    skipped_refs: set[str] = field(default_factory=set[str])
    has_product_members: bool = False
    # The product files that are there but cannot be read whole: nothing is taken from them.
    damaged_files: list[str] = field(default_factory=list[str])

    def skip(self, path: str, error: Exception) -> None:
        """Nothing is taken from the product file ``path``, which reading ended with ``error``."""
        gone = isinstance(error, FileNotFoundError)
        if not gone and path not in self.damaged_files:
            self.damaged_files.append(path)


@dataclass(frozen=True, order=True)
class ProductSource:
    """A product whose hardware program is read from another file: a variant (e.g. a color) that
    came in a product file of its own."""

    path: str
    product: str
    program: str


def collect_manufacturer_bundle(
    program_refs: Iterable[str],
    catalog: CatalogService,
    missing_products: Iterable[DeviceProduct] | None = None,
) -> ManufacturerBundle:
    """Gather manufacturer archive members for the given hardware-program refs.

    Args:
      program_refs: Distinct hardware-program (or product) refs used by the project's devices.
      catalog: The GUI catalog service (resolves a ref to its source ``.knxprod`` and manufacturer).
      missing_products: When supplied, collect only these devices' product data.
        Their refs must also be in ``program_refs``. The master is chosen from all sources.

    Returns:
      A :class:`ManufacturerBundle` with the ``extra_files`` to add, a merged
      ``knx_master.xml`` (or ``None`` if nothing resolved), and bookkeeping of what was resolved
      or skipped.
    """
    needed, skipped = program_sources(program_refs, catalog)
    selected: dict[str, dict[str, list[DeviceProduct]]] | None = None
    if missing_products is not None:
        selected = {}
        for device in missing_products:
            ref = device.hardware2program or device.product
            if not ref:
                continue
            source = catalog.get_program_source(ref)
            if source is not None:
                path, manufacturer = source
                selected.setdefault(path, {}).setdefault(manufacturer, []).append(
                    device
                )
    bundle = read_manufacturer_bundle(
        needed, selected, product_sources(missing_products or (), catalog)
    )
    bundle.skipped_refs |= skipped
    return bundle


def program_sources(
    program_refs: Iterable[str], catalog: CatalogService
) -> tuple[dict[str, set[str]], set[str]]:
    """Each source ``.knxprod`` the catalog has the given hardware-program refs from, with the
    manufacturer ids needed from it, and the refs it has no source of."""
    needed: dict[str, set[str]] = {}
    skipped: set[str] = set()
    for ref in program_refs:
        source = catalog.get_program_source(ref)
        if source is None:
            skipped.add(ref)
            continue
        knxprod_path, manufacturer_id = source
        needed.setdefault(knxprod_path, set()).add(manufacturer_id)
    return needed, skipped


def product_sources(
    devices: Iterable[DeviceProduct], catalog: CatalogService
) -> list[ProductSource]:
    """The products of ``devices`` the catalog has from another file than their program."""
    sources: set[ProductSource] = set()
    for device in devices:
        if not device.product or not device.hardware2program:
            continue
        program = catalog.get_program_source(device.hardware2program)
        own = catalog.get_product_source(device.product, device.hardware2program)
        if program is not None and own is not None and own[0] != program[0]:
            sources.add(ProductSource(own[0], device.product, device.hardware2program))
    return sorted(sources)


def _content_key(knxprod_path: str) -> list[tuple[str, int, int]]:
    """The names, checksums and sizes of the archive's files: the same wherever the archive is and
    whatever it is called. Read from its directory only; empty for an unreadable one."""
    try:
        with zipfile.ZipFile(knxprod_path) as zf:
            return sorted(
                (info.filename, info.CRC, info.file_size) for info in zf.infolist()
            )
    except (OSError, zipfile.BadZipFile):
        return []


def read_manufacturer_bundle(
    needed: dict[str, set[str]],
    selected: dict[str, dict[str, list[DeviceProduct]]] | None = None,
    variants: Collection[ProductSource] = (),
) -> ManufacturerBundle:
    """Read the master from the given sources and their manufacturer members for ``selected``.

    Without a selection, read the manufacturers in ``needed`` in full. Of the files of
    ``variants`` only the product and its catalog item are added, when the others lack it: the
    application is always that of the program's file. No catalog access
    is needed here, so the reader can also run outside the shared project lock.

    The same archives always give the same bundle: neither their paths nor the order of ``needed``
    make a difference. The files of a single archive stay as they are, in their order; what is merged
    from several is sorted. An archive that cannot be read whole adds nothing, and is named in
    ``damaged_files``.
    """
    bundle = ManufacturerBundle()
    # Most sources carry the same master: each is kept, and read by _merge_masters, only once.
    masters = PackedMembers()
    merged: set[str] = set()
    for knxprod_path in sorted(needed, key=_content_key):
        manufacturer_ids = needed[knxprod_path]
        try:
            with zipfile.ZipFile(knxprod_path) as zf:
                names = zf.namelist()
                master = (
                    read_packed(zf, "knx_master.xml")
                    if "knx_master.xml" in names
                    else None
                )
                members = [
                    name
                    for mid in sorted(manufacturer_ids)
                    for name in names
                    if not name.endswith("/")
                    and (name == f"{mid}.signature" or name.startswith(f"{mid}/"))
                ]
                files: PackedMembers | None = None
                if selected is None:
                    files = PackedMembers()
                    for name in members:
                        # What an earlier archive has already is only read to be merged.
                        merges = name.endswith(".xml") and name.count("/") == 1
                        if merges or name not in bundle.extra_files:
                            files.put(name, read_packed(zf, name))
                elif manufacturers := selected.get(knxprod_path):
                    products = [
                        d for devices in manufacturers.values() for d in devices
                    ]
                    folders = set(manufacturers) | {
                        manufacturer_id(d.application)
                        for d in products
                        if d.application
                    }
                    files = read_product_subset(
                        zf,
                        [
                            name
                            for name in names
                            if not name.endswith("/")
                            and name.partition("/")[0].removesuffix(".signature")
                            in folders
                        ],
                        (d.product for d in products),
                        (d.hardware2program for d in products),
                        (d.application for d in products),
                    )
        except _UNREADABLE as e:
            # Source archive gone or damaged: skip every ref that pointed at it.
            bundle.skipped_refs.update(manufacturer_ids)
            bundle.skip(knxprod_path, e)
            continue
        # Only now, as the archive was read whole.
        if master is not None:
            masters.put(master.sha1.hex(), master)
        bundle.has_product_members |= bool(members)
        if files is None:
            continue
        before = PackedMembers(bundle.extra_files)
        if selected is None:
            for name in files:
                if name not in bundle.extra_files:
                    bundle.extra_files.put(name, files.held(name))
                else:
                    data = bundle.extra_files[name]
                    both = merge_manufacturer_xml(data, files[name])
                    if both is not data:
                        bundle.extra_files[name] = both
        else:
            bundle.extra_files = merge_members(bundle.extra_files, files)
        merged.update(
            name
            for name in before
            if bundle.extra_files.held(name) is not before.held(name)
        )
        bundle.resolved_manufacturers.update(manufacturer_ids)

    added = _add_products(bundle, variants)
    merged |= added
    if len(needed) > 1 or added:
        bundle.extra_files = bundle.extra_files.select(sorted(bundle.extra_files))
        for name in filter(is_manufacturer_file, merged):
            bundle.extra_files[name] = sort_manufacturer_xml(bundle.extra_files[name])
    bundle.master_xml = _merge_masters(masters.values())
    return bundle


def _add_products(
    bundle: ManufacturerBundle, products: Collection[ProductSource]
) -> set[str]:
    """Add each of ``products`` that ``bundle`` lacks; the names of the files changed."""
    before = PackedMembers(bundle.extra_files)
    if products:
        known = defined_products(before)
        for source in sorted(products, key=lambda s: (s.product, s.program)):
            if source.product in known:
                continue
            folder = f"{manufacturer_id(source.product)}/"
            try:
                with zipfile.ZipFile(source.path) as zf:
                    members = PackedMembers()
                    for name in zf.namelist():
                        if (
                            name.startswith(folder)
                            and not name.endswith("/")
                            and (is_manufacturer_file(name) or "/Baggages/" in name)
                        ):
                            members.put(name, read_packed(zf, name))
                entry = product_entry(members, source.product, source.program)
            except _UNREADABLE as e:
                bundle.skip(source.path, e)
                continue  # left out: the export names the device
            bundle.extra_files = merge_members(bundle.extra_files, entry)
    return {
        name
        for name in before
        if bundle.extra_files.held(name) is not before.held(name)
    }


def catalog_export_sources(
    devices: list[DeviceProduct],
    missing: list[DeviceProduct] | None,
    *,
    catalog: CatalogService,
    log: Logger | None = None,
    on_collected: Callable[[], None] | None = None,
    on_damaged: Callable[[list[str]], None] | None = None,
) -> tuple[PackedMembers, bytes | None, bool]:
    """Supply the missing product members and the catalog master to the project exporter.
    ``on_damaged`` gets the product files nothing was taken from as they cannot be read whole."""
    refs = {d.hardware2program or d.product for d in devices} - {""}
    try:
        bundle = collect_manufacturer_bundle(refs, catalog, missing)
    except Exception as e:
        if log is None:
            raise
        log.warning("manufacturer bundle failed", error=f"{type(e).__name__}: {e}")
        return PackedMembers(), None, False
    finally:
        if on_collected is not None:
            on_collected()
    if on_damaged is not None:
        on_damaged(bundle.damaged_files)
    if log is not None:
        if bundle.damaged_files:
            log.warning(
                "product files cannot be read whole, nothing was taken from them",
                files=", ".join(bundle.damaged_files),
                shown="dialog",
            )
        log.info(
            "manufacturer bundle collected",
            manufacturers=len(bundle.resolved_manufacturers),
            files=len(bundle.extra_files),
            skipped=len(bundle.skipped_refs),
        )
    return bundle.extra_files, bundle.master_xml, bundle.has_product_members


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _find_manufacturers(root: ET.Element) -> ET.Element | None:
    for el in root.iter():
        if _localname(el.tag) == "Manufacturers":
            return el
    return None


def _merge_masters(masters: Collection[bytes]) -> bytes | None:
    """Merge several ``knx_master.xml`` blobs into one, unioning their ``<Manufacturer>`` entries.

    The blob with the most manufacturers is the base (it carries the full MasterData the importer needs);
    manufacturers present only in the others are appended to it.

    Genuine ``knx_master.xml`` carries a ``MasterData`` ``Signature`` over its exact bytes, and the
    importer rejects the whole import ("Invalid import data") when that signature no longer matches the
    content. Re-serializing the parsed tree changes the bytes (BOM, attribute order, whitespace,
    self-closing style) and thus breaks the signature — so we only re-serialize when a real merge
    across sources actually adds a manufacturer. In the common single-source case (or when every
    other master's manufacturers are already in the base) we return the base blob **verbatim**,
    keeping its signature valid.
    """
    # Read one after the other: only the base and the first entry of each manufacturer are kept.
    base_blob: bytes | None = None
    base = base_container = None
    most = -1
    entries: dict[str | None, ET.Element] = {}
    for blob in masters:
        root = ET.fromstring(blob)
        container = _find_manufacturers(root)
        for manufacturer in container if container is not None else ():
            entries.setdefault(manufacturer.get("Id"), manufacturer)
        count = len(container) if container is not None else 0
        if count > most:
            base_blob, base, base_container, most = blob, root, container, count
    if base is None or base_container is None:
        return base_blob

    known = {m.get("Id") for m in base_container}
    added = [entry for mid, entry in entries.items() if mid not in known]
    # Nothing added: keep the base's original bytes so its MasterData signature stays valid.
    if not added:
        return base_blob
    base_container.extend(added)

    # A real merge changed the content: the signature can no longer be valid, so blank it out
    # rather than shipping a mismatched one (a signed master can be supplied separately if needed).
    master_data = next(
        (el for el in base.iter() if _localname(el.tag) == "MasterData"), None
    )
    if master_data is not None and master_data.get("Signature"):
        master_data.set("Signature", "")
    # Keep the default namespace unprefixed so the merged master parses like the originals.
    if base.tag.startswith("{"):
        ET.register_namespace("", base.tag[1:].split("}", 1)[0])
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(
        base, encoding="unicode"
    ).encode("utf-8")
