"""What a product archive provides, read from its catalog and hardware lists only.

Much quicker than loading the archive (which parses every application): it tells whether an
import would change the catalog, and which product versions an imported file lists."""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from xml.etree import ElementTree as ET

from xknxeditor.catalog.core.translated_names import (
    Translations,
    item_names,
    product_names,
)
from xknxeditor.prod import Archive


@dataclass(frozen=True, slots=True)
class ArchiveVersions:
    """The catalog items and hardware programs of a product archive, and its product versions
    (product and hardware program of each catalog item). ``loadable`` are the hardware programs
    whose application program the archive holds. ``uncataloged`` are those of ``versions``
    no ``Catalog.xml`` tells of and whose application program the archive holds, or whose hardware
    program names none (a power supply), with the name of the product. ``names`` are the
    translated names of the products and catalog items, by id and language."""

    items: frozenset[str]
    programs: frozenset[str]
    versions: frozenset[tuple[str, str]]
    loadable: frozenset[str] = frozenset()
    uncataloged: dict[tuple[str, str], str | None] = field(
        default_factory=dict[tuple[str, str], str | None]
    )
    names: dict[str, Translations] = field(default_factory=dict[str, Translations])


def _elements(xml: bytes, name: str) -> list[dict[str, str]]:
    """The attributes of every element called ``name`` (in any namespace) in ``xml``."""
    found: list[dict[str, str]] = []
    for _event, element in ET.iterparse(io.BytesIO(xml)):
        if element.tag.rpartition("}")[2] == name:
            found.append(dict(element.attrib))
    return found


@dataclass(frozen=True, slots=True)
class _HardwareVersions:
    """The hardware programs of a ``Hardware.xml`` with the application programs each names, and
    each product (with its name) with each program of the same hardware."""

    programs: dict[str, list[str]]
    versions: dict[tuple[str, str], str | None]


def _hardware_versions(xml: bytes) -> _HardwareVersions:
    all_programs: dict[str, list[str]] = {}
    versions: dict[tuple[str, str], str | None] = {}
    for _event, element in ET.iterparse(io.BytesIO(xml)):
        name = element.tag.rpartition("}")[2]
        if name == "Hardware2Program" and (ident := element.get("Id")) is not None:
            all_programs[ident] = [
                ref
                for child in element.iter()
                if child.tag.rpartition("}")[2] == "ApplicationProgramRef"
                and (ref := child.get("RefId"))
            ]
        # the list of hardware is called "Hardware" too, without an Id
        if name != "Hardware" or "Id" not in element.attrib:
            continue
        products: dict[str, str | None] = {}
        programs: list[str] = []
        for child in element.iter():
            name = child.tag.rpartition("}")[2]
            if (ident := child.get("Id")) is None:
                continue
            if name == "Product":
                products[ident] = child.get("Text")
            elif name == "Hardware2Program":
                programs.append(ident)
        versions.update(
            ((product, program), name)
            for product, name in products.items()
            for program in programs
        )
        element.clear()
    return _HardwareVersions(all_programs, versions)


def _loadable(hardware: _HardwareVersions, applications: set[str]) -> set[str]:
    """The programs of ``hardware`` that name one of ``applications``. A project's hardware list
    names every program of the hardware, but the project only brings the application programs it
    uses."""
    return {
        program
        for program, named in hardware.programs.items()
        if not applications.isdisjoint(named)
    }


def _uncataloged(
    hardware: _HardwareVersions, applications: set[str]
) -> dict[tuple[str, str], str | None]:
    """The versions of ``hardware`` that can be loaded with ``applications``, and those that need no
    application program: their hardware program names none."""
    usable = _loadable(hardware, applications) | {
        program for program, named in hardware.programs.items() if not named
    }
    return {
        version: name
        for version, name in hardware.versions.items()
        if version[1] in usable
    }


def _application_ids(archive: Archive) -> set[str]:
    return {
        app_id
        for manufacturer_id in archive.manufacturer_ids
        for app_id in archive.application_ids(manufacturer_id)
    }


def uncataloged_versions(path: str) -> dict[tuple[str, str], str | None]:
    """Only :attr:`ArchiveVersions.uncataloged` of the archive at ``path``: quicker, as a
    manufacturer with a ``Catalog.xml`` is not read."""
    uncataloged: dict[tuple[str, str], str | None] = {}
    with Archive(path, require_catalog=False) as archive:
        applications = _application_ids(archive)
        for manufacturer_id in sorted(archive.manufacturer_ids):
            if archive.has_hardware(manufacturer_id) and not archive.has_catalog(
                manufacturer_id
            ):
                hardware = _hardware_versions(archive.get_hardware_xml(manufacturer_id))
                uncataloged.update(_uncataloged(hardware, applications))
    return uncataloged


def archive_versions(
    content: bytes | str, *, require_catalog: bool = True
) -> ArchiveVersions:
    """The catalog items, hardware programs and product versions ``content`` (a product archive
    or the path of one) provides. A catalog item counts only with a hardware program, as the import takes it; a
    version needs a product too. A manufacturer without ``Catalog.xml`` (a product database
    converted without catalog entries, or a project's product data) provides each product of a
    hardware with each of its hardware programs. Raises
    :class:`~xknxeditor.prod.errors.ArchiveError` for an archive the import would refuse."""
    items: set[str] = set()
    programs: set[str] = set()
    versions: set[tuple[str, str]] = set()
    loadable: set[str] = set()
    uncataloged: dict[tuple[str, str], str | None] = {}
    names: dict[str, Translations] = {}
    with Archive(content, require_catalog=require_catalog) as archive:
        applications = _application_ids(archive)
        for manufacturer_id in sorted(archive.manufacturer_ids):
            if not archive.has_hardware(manufacturer_id):
                continue
            hardware_xml = archive.get_hardware_xml(manufacturer_id)
            hardware = _hardware_versions(hardware_xml)
            names.update(product_names(hardware_xml))
            programs.update(hardware.programs)
            loadable.update(_loadable(hardware, applications))
            if not archive.has_catalog(manufacturer_id):
                versions.update(hardware.versions)
                uncataloged.update(_uncataloged(hardware, applications))
                continue
            catalog = archive.get_catalog_xml(manufacturer_id)
            names.update(item_names(catalog))
            for item in _elements(catalog, "CatalogItem"):
                program = item.get("Hardware2ProgramRefId")
                if not program or "Id" not in item:
                    continue
                items.add(item["Id"])
                if product := item.get("ProductRefId"):
                    versions.add((product, program))
    return ArchiveVersions(
        frozenset(items),
        frozenset(programs),
        frozenset(versions),
        frozenset(loadable),
        uncataloged,
        names,
    )
