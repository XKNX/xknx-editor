"""The names of products in other languages than the one the manufacturer wrote them in.

A product file has them in two places: the text of the product (``Hardware.xml``), which a new
device is named with, and the name of its catalog item (``Catalog.xml``). The catalog keeps those
of every language, so another product language needs no new import."""

from __future__ import annotations

import io
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from xknxeditor.catalog.core.stored_files import (
    resolve_stored,
    stored_name,
    stored_paths,
)
from xknxeditor.catalog.models import (
    CatalogMarker,
    CatalogSectionProduct,
    HardwareProduct,
    HardwareProgram,
    ProductFile,
    TranslatedName,
    UncatalogedProduct,
)
from xknxeditor.prod import Archive

logger = logging.getLogger(__name__)

Names = dict[str, str]
"""Names by language identifier in lower case ("de-de"), in the order of the product file."""


@dataclass(frozen=True)
class Translations:
    """What a product file tells of the names of a product or catalog item."""

    written_in: str
    """The language of its main name, without the region ("de"; "" when the file does not tell)."""
    names: Names
    """Its names in other languages."""


# With the name of a stored file: its names are in the catalog.
_NAMES_READ = "names-read:"
# Ids asked for in one query, well below SQLite's limit of parameters.
_IDS_PER_QUERY = 500


def _base(language: str) -> str:
    return language.split("-")[0]


def name_in(names: Mapping[str, str], languages: str) -> str | None:
    """The name in ``languages`` ("de-DE", or several in order of preference, comma separated),
    each else in the same language of another region; ``None`` without one."""
    for language in languages.lower().split(","):
        wanted = language.strip()
        if name := names.get(wanted):
            return name
        for code, name in names.items():
            if name and _base(code) == _base(wanted):
                return name
    return None


def names_of(
    product: Mapping[str, str] | None, item: Mapping[str, str] | None
) -> Names:
    """The names of a product: its own, and those of its catalog item in the languages it has none
    in, not even for another region."""
    names = dict(product or {})
    own = {_base(code) for code in names}
    names.update(
        (code, name) for code, name in (item or {}).items() if _base(code) not in own
    )
    return names


def _read(xml: bytes, element_name: str, attribute: str) -> dict[str, Translations]:
    """The translations of ``attribute`` of every element called ``element_name`` in ``xml``, by
    its id. Not the ones into the language it is written in: that is its main name."""
    written_in: dict[str, str] = {}
    found: dict[str, Names] = {}
    language = ref = ""
    for event, element in ET.iterparse(io.BytesIO(xml), events=("start", "end")):
        tag = element.tag.rpartition("}")[2]
        if event == "end":
            if tag in ("Hardware", "TranslationUnit"):
                element.clear()
        elif tag == "Language":
            language = (element.get("Identifier") or "").lower()
        elif tag == "TranslationElement":
            ref = element.get("RefId") or ""
        elif tag == "Translation":
            text = element.get("Text")
            if language and ref and text and element.get("AttributeName") == attribute:
                found.setdefault(ref, {}).setdefault(language, text)
        elif tag == element_name and (ident := element.get("Id")) is not None:
            written_in[ident] = _base((element.get("DefaultLanguage") or "").lower())
    return {
        ident: Translations(
            own,
            {
                code: name
                for code, name in found.get(ident, {}).items()
                if _base(code) != own
            },
        )
        for ident, own in written_in.items()
    }


def product_names(hardware_xml: bytes) -> dict[str, Translations]:
    """The translated names of the products of a ``Hardware.xml``, by product id."""
    return _read(hardware_xml, "Product", "Text")


def item_names(catalog_xml: bytes) -> dict[str, Translations]:
    """The translated names of the catalog items of a ``Catalog.xml``, by item id."""
    return _read(catalog_xml, "CatalogItem", "Name")


def _translated_names(content: bytes) -> dict[str, Translations]:
    """The translated names in a product archive, by the id of the product or catalog item."""
    names: dict[str, Translations] = {}
    with Archive(content, require_catalog=False) as archive:
        for manufacturer_id in sorted(archive.manufacturer_ids):
            if archive.has_hardware(manufacturer_id):
                names.update(product_names(archive.get_hardware_xml(manufacturer_id)))
            if archive.has_catalog(manufacturer_id):
                names.update(item_names(archive.get_catalog_xml(manufacturer_id)))
    return names


def _in_catalog(session: Session, ids: Iterable[str]) -> set[str]:
    """Those of ``ids`` that are a product or a catalog item of the catalog."""
    ordered = sorted(ids)
    known: set[str] = set()
    for start in range(0, len(ordered), _IDS_PER_QUERY):
        chunk = ordered[start : start + _IDS_PER_QUERY]
        for column in (
            HardwareProduct.id,
            CatalogSectionProduct.id,
            CatalogSectionProduct.product_ref_id,
            UncatalogedProduct.product_ref_id,
        ):
            known.update(
                ident
                for ident in session.scalars(select(column).where(column.in_(chunk)))
                if ident is not None
            )
    return known


def store_names(session: Session, names: Mapping[str, Translations]) -> None:
    """Keep the ``names`` of what the catalog has, without committing. They replace those it knows
    from an earlier file; the languages only that one had stay, except the one the product is
    written in now: its main name is the name in it."""
    session.flush()
    for ident in sorted(_in_catalog(session, names)):
        new = names[ident]
        kept = session.scalar(
            select(TranslatedName.names).where(TranslatedName.ref_id == ident)
        )
        if kept is None:
            if new.names:
                session.execute(
                    sqlite_insert(TranslatedName)
                    .values(ref_id=ident, names=new.names)
                    .on_conflict_do_nothing()
                )
            continue
        # The new ones first: they count for another region of their language too (see name_in).
        both = new.names | {
            code: name
            for code, name in kept.items()
            if code not in new.names and _base(code) != new.written_in
        }
        if list(both.items()) != list(kept.items()):
            session.execute(
                update(TranslatedName)
                .where(TranslatedName.ref_id == ident)
                .values(names=both)
            )


def mark_names_read(session: Session, file: str) -> None:
    """Note that the catalog has the names of the stored file ``file``, without committing."""
    session.execute(
        sqlite_insert(CatalogMarker)
        .values(name=f"{_NAMES_READ}{file}")
        .on_conflict_do_nothing()
    )


def _forget_names_read(session: Session, files: Iterable[str]) -> None:
    """Let the names of the stored ``files`` be read again, without committing."""
    session.execute(
        delete(CatalogMarker).where(
            CatalogMarker.name.in_([f"{_NAMES_READ}{file}" for file in files])
        )
    )


def _age(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _files_with(session: Session, ids: Iterable[str]) -> set[str]:
    """The stored files with, or with a hardware program of, the products and catalog items ``ids``."""
    ordered = sorted(ids)
    program, item, product = HardwareProgram, CatalogSectionProduct, HardwareProduct
    paths: set[str] = set()
    for start in range(0, len(ordered), _IDS_PER_QUERY):
        chunk = ordered[start : start + _IDS_PER_QUERY]
        # A catalog of an older version may not have the products themselves.
        for query in (
            select(program.knxprod_path)
            .join(item, item.hardware_program_id == program.id)
            .where(item.id.in_(chunk)),
            select(program.knxprod_path)
            .join(product, product.hardware_id == program.hardware_id)
            .where(product.id.in_(chunk)),
            select(ProductFile.knxprod_path).where(
                ProductFile.product_ref_id.in_(chunk)
            ),
        ):
            paths.update(session.scalars(query.distinct()))
    return {stored_name(path) for path in paths}


def read_stored_names(session: Session, store: Path) -> int:
    """Read the names from the stored files they were not read from yet: imported by a version of
    the editor that did not keep them. How many files were read.

    The oldest is read first, so of two files with the same product the later import tells its
    name, as it does for a new import. For the same reason a later file with a product of the one
    read is read once more.

    Each file is committed on its own. A broken one is left out; one that is not there or cannot be
    opened just now is tried again by the next call."""
    marked = {
        name.removeprefix(_NAMES_READ)
        for name in session.scalars(
            select(CatalogMarker.name).where(CatalogMarker.name.startswith(_NAMES_READ))
        )
    }
    files = {
        stored_name(path): Path(resolve_stored(path, store))
        for path in stored_paths(session)
    }
    if gone := marked - files.keys():
        _forget_names_read(session, gone)
        session.commit()
    read = 0
    unread = {name: _age(path) for name, path in files.items() if name not in marked}
    while unread:
        name = min(unread, key=lambda name: (unread[name], name))
        age = unread.pop(name)
        path = files[name]
        try:
            content = path.read_bytes()
        except OSError as exc:  # may work at the next start
            logger.warning("names of a stored file not read: %s: %s", name, exc)
            continue
        try:
            names = _translated_names(content)
        except Exception as exc:  # a broken archive raises errors of many kinds
            logger.warning("names of a stored file not readable: %s: %s", name, exc)
            names = {}
        store_names(session, names)
        mark_names_read(session, name)
        later = {
            other: other_age
            for other in _files_with(session, names) - unread.keys()
            if other in files and (other_age := _age(files[other])) > age
        }
        # Committed together with this file: an end in between leaves them to the next call.
        _forget_names_read(session, later)
        session.commit()
        unread |= later
        read += 1
    return read
