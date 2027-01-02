"""Merge manufacturer product data (``M-XXXX/*`` archive members) from several sources.

A manufacturer's ``Hardware.xml``/``Catalog.xml``/``Baggages.xml`` exist once per source (the
project's own product data, each ``.knxprod``); :func:`merge_manufacturer_xml` adds what another
source's file has to a base file. :func:`combine_product_members` builds an export's product data
from the project's own (kept exactly) plus what its devices need from other sources;
:func:`add_product_members` the same for what the project stores itself.
:func:`sort_manufacturer_xml` gives a merged file an order that does not depend on its sources.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from xknxeditor.proj.core.packed_members import PackedMembers, held
from xknxeditor.proj.core.product_prune import prune_product_members

_KNX_PROJECT_NS = "http://knx.org/xml/project/"

# Attributes that identify an element among its siblings in manufacturer data, in order.
_KEY_ATTRIBUTES = ("Id", "RefId", "Identifier", "AttributeName")

# The elements :func:`sort_manufacturer_xml` sorts among their siblings, in the order of the schema
# where two of them are siblings. Not here: the applications of a hardware program, of which the
# first one counts.
_SORTED_ELEMENTS = {
    name: position
    for position, name in enumerate(
        (
            *("Hardware", "Product", "Hardware2Program"),
            *("CatalogSection", "CatalogItem", "Baggage"),
            *("Language", "TranslationUnit", "TranslationElement", "Translation"),
        )
    )
}


def _localname(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _namespace(tag: str) -> str:
    return tag[1:].split("}", 1)[0] if tag.startswith("{") else ""


def _element_key(element: ET.Element) -> tuple[str, str] | None:
    for attribute in _KEY_ATTRIBUTES:
        value = element.get(attribute)
        if value is not None:
            return attribute, value
    return None


def _merge_elements(base: ET.Element, extra: ET.Element) -> bool:
    """Add to ``base`` what ``extra`` has and it lacks: children are matched by tag and their
    ``Id``/``RefId``/``Identifier``/``AttributeName``, a child without one by tag when ``base``
    has exactly one such child (containers like ``Hardware`` or ``Languages``); matched children
    are merged the same way, the others appended. Returns whether anything was added."""
    keyed: dict[tuple[str, tuple[str, str]], ET.Element] = {}
    unkeyed: dict[str, list[ET.Element]] = {}
    for child in base:
        key = _element_key(child)
        if key is None:
            unkeyed.setdefault(child.tag, []).append(child)
        else:
            keyed[(child.tag, key)] = child
    added = False
    for child in extra:
        key = _element_key(child)
        if key is not None:
            match = keyed.get((child.tag, key))
        else:
            same = unkeyed.get(child.tag, [])
            match = same[0] if len(same) == 1 else None
            if match is None and any(
                ET.tostring(child) == ET.tostring(other) for other in same
            ):
                continue
        if match is not None:
            added = _merge_elements(match, child) or added
            continue
        base.append(child)
        if key is not None:
            keyed[(child.tag, key)] = child
        else:
            unkeyed.setdefault(child.tag, []).append(child)
        added = True
    return added


def merge_manufacturer_xml(base: bytes, extra: bytes) -> bytes:
    """Merge a manufacturer XML file (``Hardware.xml``, ``Catalog.xml``) from another source into
    ``base``. A source of another KNX schema version (``project/20`` into ``project/23``) is merged
    in the base's namespace. ``base`` is returned verbatim when ``extra`` adds nothing or either
    does not parse."""
    try:
        base_root = ET.fromstring(base)
        extra_root = ET.fromstring(extra)
    except ET.ParseError:
        return base
    base_ns, extra_ns = _namespace(base_root.tag), _namespace(extra_root.tag)
    if base_ns != extra_ns:
        if not (
            base_ns.startswith(_KNX_PROJECT_NS) and extra_ns.startswith(_KNX_PROJECT_NS)
        ):
            return base
        for element in extra_root.iter():
            if _namespace(element.tag) == extra_ns:
                element.tag = f"{{{base_ns}}}{_localname(element.tag)}"
    if base_root.tag != extra_root.tag or not _merge_elements(base_root, extra_root):
        return base
    return _serialize(base_root)


def _serialize(root: ET.Element) -> bytes:
    # Keep the default namespace unprefixed so the file parses like the originals.
    if root.tag.startswith("{"):
        ET.register_namespace("", _namespace(root.tag))
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(
        root, encoding="unicode"
    ).encode("utf-8")


def sort_manufacturer_xml(data: bytes) -> bytes:
    """A merged manufacturer file (``Hardware.xml``, ``Catalog.xml``, ``Baggages.xml``) with its
    entries sorted by their ids and evenly indented, so that it does not show which entry came
    from which source, nor in which order they were merged. Not for application programs, where
    the order has a meaning."""
    root = ET.fromstring(data)
    for parent in root.iter():
        keyed: list[tuple[tuple[int, tuple[str, str]], ET.Element]] = []
        for child in parent:
            position = _SORTED_ELEMENTS.get(_localname(child.tag))
            key = _element_key(child)
            if position is None or key is None:
                break
            keyed.append(((position, key), child))
        else:
            parent[:] = [child for _, child in sorted(keyed, key=lambda item: item[0])]
    ET.indent(root)
    return _serialize(root)


@dataclass(frozen=True, slots=True)
class DeviceProduct:
    """The product data refs of one device. ``imported`` is true for a device that came with the
    project's own product data (imported from a ``.knxproj``), false for one added in the editor."""

    product: str
    hardware2program: str
    application: str
    imported: bool


def is_manufacturer_file(name: str) -> bool:
    """A file directly in an ``M-XXXX/`` folder that :func:`merge_manufacturer_xml` can merge
    (``Hardware.xml``, ``Catalog.xml``, ``Baggages.xml``), not an application program."""
    folder, _, file = name.partition("/")
    return (
        folder.startswith("M-")
        and "/" not in file
        and file.endswith(".xml")
        and not file.startswith(f"{folder}_A-")
    )


def merge_members(
    base: Mapping[str, bytes], extra: Mapping[str, bytes]
) -> PackedMembers:
    """``base`` plus the members of ``extra`` it lacks; a manufacturer file both have gets what
    ``extra``'s adds (:func:`merge_manufacturer_xml`), other files of the same name are the same data
    and stay as in ``base``."""
    result = PackedMembers(base)
    for name in extra:
        if name in result and is_manufacturer_file(name):
            _merge_into(result, name, extra[name])
    result.add_missing(extra)
    return result


def _merge_into(members: PackedMembers, name: str, extra: bytes) -> None:
    """Merge ``extra`` into the manufacturer file ``name`` of ``members``, which stays as it is
    held when that adds nothing."""
    data = members[name]
    merged = merge_manufacturer_xml(data, extra)
    if merged is not data:
        members[name] = merged


def defined_programs(members: Mapping[str, bytes]) -> set[str]:
    """Every ``Hardware2Program`` id the members' ``Hardware.xml`` files declare."""
    return _defined(members, "Hardware2Program")


def defined_products(members: Mapping[str, bytes]) -> set[str]:
    """Every ``Product`` id the members' ``Hardware.xml`` files declare."""
    return _defined(members, "Product")


def _defined(members: Mapping[str, bytes], tag: str) -> set[str]:
    ids: set[str] = set()
    for name in members:
        if not name.endswith("/Hardware.xml"):
            continue
        try:
            root = ET.fromstring(members[name])
        except ET.ParseError:
            continue
        ids |= {el.get("Id", "") for el in root.iter() if _localname(el.tag) == tag}
    return ids


def product_entry(
    members: Mapping[str, bytes], product: str, program: str
) -> PackedMembers:
    """Only the ``product`` of ``members`` (one manufacturer's files) with its catalog item for
    the hardware ``program`` and the baggages both refer to: what a variant (e.g. a color) adds
    to the data of another one with the same program. Not the program itself, nor its application:
    another file with the same ids can have other ones. Empty when ``members`` lack the product."""
    entry = PackedMembers()
    if product not in defined_products(members):
        return entry
    files = {
        name: members[name]
        for name in members
        if name.endswith(("/Hardware.xml", "/Catalog.xml")) and name.count("/") == 1
    }
    subset, _ = prune_product_members(files, {product}, {program}, ())
    refs: set[str] = set()
    for name in subset:
        root = ET.fromstring(subset[name])
        if name.endswith("/Hardware.xml"):
            _remove_programs(root)
        refs |= {
            ref
            for element in root.iter()
            if _localname(element.tag) == "Baggage" and (ref := element.get("RefId"))
        }
        entry[name] = _serialize(root)
    listing = next((n for n in members if n.endswith("/Baggages.xml")), None)
    if refs and listing is not None and listing.count("/") == 1:
        root = ET.fromstring(members[listing])
        for parent in list(root.iter()):
            for baggage in list(parent):
                if _localname(baggage.tag) != "Baggage":
                    continue
                if baggage.get("Id") not in refs:
                    parent.remove(baggage)
                    continue
                folder = baggage.get("TargetPath", "").replace("\\", "/").strip("/")
                parts = (listing[:-4], folder, baggage.get("Name", ""))
                path = "/".join(part for part in parts if part)
                if path in members:
                    entry[path] = members[path]
        entry[listing] = _serialize(root)
    return entry


def _remove_programs(root: ET.Element) -> None:
    """Take the hardware programs out of a ``Hardware.xml``, with their translations."""
    programs = {
        element.get("Id")
        for element in root.iter()
        if _localname(element.tag) == "Hardware2Program"
    }
    for parent in list(root.iter()):
        for child in list(parent):
            tag = _localname(child.tag)
            if tag == "Hardware2Programs" or (
                tag in ("TranslationUnit", "TranslationElement")
                and child.get("RefId") in programs
            ):
                parent.remove(child)


def manufacturer_id(ref: str) -> str:
    """The manufacturer prefix of a KNX product, hardware or application reference."""
    return ref.split("_", 1)[0]


def _hardware_index(
    *sources: Mapping[str, bytes],
) -> tuple[set[str], dict[str, set[str]], set[str]]:
    """``(products, hardware2program -> app refs, member names)`` declared in ``sources``."""
    products: set[str] = set()
    programs: dict[str, set[str]] = {}
    names = {name for source in sources for name in source}
    for source in sources:
        for name in source:
            if not name.endswith("/Hardware.xml"):
                continue
            try:
                root = ET.fromstring(source[name])
            except ET.ParseError:
                continue
            for element in root.iter():
                ref = element.get("Id")
                if not ref:
                    continue
                tag = _localname(element.tag)
                if tag == "Product":
                    products.add(ref)
                elif tag == "Hardware2Program":
                    programs.setdefault(ref, set()).update(
                        app_ref
                        for child in element
                        if _localname(child.tag) == "ApplicationProgramRef"
                        and (app_ref := child.get("RefId"))
                    )
    return products, programs, names


def referenced_applications(
    members: Mapping[str, bytes], programs: Iterable[str]
) -> set[str]:
    _, index, _ = _hardware_index(members)
    return {ref for program in programs for ref in index.get(program, ())}


def missing_product_devices(
    devices: Iterable[DeviceProduct], *sources: Mapping[str, bytes]
) -> list[DeviceProduct]:
    """Devices whose product, hardware program or application data the sources lack."""
    products, programs, names = _hardware_index(*sources)
    return [
        device
        for device in devices
        if (device.product and device.product not in products)
        or (device.hardware2program and device.hardware2program not in programs)
        or any(
            f"{manufacturer_id(app)}/{app}.xml" not in names
            for app in programs.get(device.hardware2program, set())
            | {device.application}
            if app
        )
    ]


def missing_product_refs(
    devices: Iterable[DeviceProduct], *sources: Mapping[str, bytes]
) -> list[str]:
    """Sorted descriptions of product, hardware program and application refs ``sources`` lack."""
    products, programs, names = _hardware_index(*sources)
    missing: set[str] = set()
    for device in devices:
        if device.product and device.product not in products:
            missing.add(f"product {device.product}")
        if device.hardware2program and device.hardware2program not in programs:
            missing.add(f"hardware2program {device.hardware2program}")
        for app in programs.get(device.hardware2program, set()) | {device.application}:
            if app and f"{manufacturer_id(app)}/{app}.xml" not in names:
                missing.add(f"application program {app}")
    return sorted(missing)


def _subset(
    members: Mapping[str, bytes], devices: Iterable[DeviceProduct]
) -> PackedMembers:
    """``members`` reduced to the product data of ``devices``."""
    devices = list(devices)
    subset, _ = prune_product_members(
        members,
        {d.product for d in devices},
        {d.hardware2program for d in devices},
        {d.application for d in devices},
    )
    return subset


def combine_product_members(
    own: Mapping[str, bytes],
    sources: Mapping[str, bytes],
    devices: Iterable[DeviceProduct],
) -> PackedMembers:
    """The product data an export writes: the project's ``own`` members exactly, plus, from
    ``sources`` (the product files the devices were added from), the data of each device whose
    product, hardware program or application the own data lacks.

    Only what those devices use is added: their hardware, products and programs, their application
    programs and baggages. A catalog entry is added for a device added in the editor, as one is when
    a product is inserted into a project; a device of the project's own data whose application was
    replaced keeps the catalog as it was. Without own catalog data for a manufacturer, the entries
    of all its added devices are written. A project without own product data (created in the editor)
    writes what its devices use of ``sources``, not every product of a file that holds a whole
    manufacturer catalog; ``sources`` unchanged only when a device names neither its product nor
    its ``Hardware2Program``, so what it uses is not known."""
    if not own:
        devices = list(devices)
        if not devices or any(not (d.product or d.hardware2program) for d in devices):
            return PackedMembers(sources)
        return _subset(sources, devices)
    return add_product_members(own, sources, devices)


def add_product_members(
    own: Mapping[str, bytes],
    sources: Mapping[str, bytes],
    devices: Iterable[DeviceProduct],
) -> PackedMembers:
    """Add the devices' product data that ``own`` lacks (see :func:`combine_product_members`)."""
    result = PackedMembers(own)
    if not sources:
        return result
    missing = missing_product_devices(devices, own)
    if not missing:
        return result
    own_catalogs = {
        name.split("/", 1)[0] for name in own if name.endswith("/Catalog.xml")
    }
    listed = [
        d
        for d in missing
        if not d.imported
        or manufacturer_id(d.hardware2program or d.product) not in own_catalogs
    ]
    data_subset = _subset(sources, missing)
    if len(listed) == len(missing):
        catalog_subset = data_subset
    else:
        catalog_subset = _subset(sources, listed) if listed else PackedMembers()
    for name in data_subset:
        subset = data_subset
        if name.endswith("/Catalog.xml"):
            if name not in catalog_subset:
                continue
            subset = catalog_subset
        if name not in result:
            result.put(name, held(subset, name))
        elif is_manufacturer_file(name):
            _merge_into(result, name, subset[name])
    return result
