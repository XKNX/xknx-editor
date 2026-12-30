"""Product-first catalog queries (orderable items with their program/application refs)."""

from __future__ import annotations

import dataclasses
import datetime
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Case, ColumnElement, Select, case, exists, func, select
from sqlalchemy.orm import InstrumentedAttribute, Session, aliased

from xknxeditor.catalog.core.applications import has_application_file
from xknxeditor.catalog.core.translated_names import name_in, names_of
from xknxeditor.catalog.models import (
    Application,
    CatalogSectionProduct,
    Hardware,
    HardwareProduct,
    HardwareProgram,
    HardwareProgramMediumType,
    Manufacturer,
    TranslatedName,
    UncatalogedProduct,
)

# The names of a product and of its catalog item in other languages.
_ProductNames = aliased(TranslatedName)
_ItemNames = aliased(TranslatedName)


@dataclass
class ProductSummary:
    """Product refs (product_ref_id + hw2program) with display fields. The queries give the main
    name as ``name``; :meth:`in_language` gives the product as shown in a language."""

    product_ref_id: str
    hardware2program_ref_id: str
    name: str | None
    order_number: str | None
    application_id: str | None
    manufacturer_id: str
    manufacturer_name: str | None
    application_version: int | None = None
    hardware_name: str | None = None
    application_name: str | None = None
    is_rail_mounted: bool | None = None
    width_mm: float | None = None
    bus_current: float | None = None
    # Whether the hardware is a power supply (``Hardware/@IsPowerSupply``).
    is_power_supply: bool | None = None
    # The name the manufacturer lists the product under, whatever language ``name`` is in.
    main_name: str | None = None
    # Its names in other languages, by language identifier in lower case ("de-de").
    translations: dict[str, str] = field(default_factory=dict[str, str], repr=False)
    # Whether a catalog item lists it (a product a project brought has none).
    has_catalog_item: bool = True

    def translated_name(self, languages: str) -> str | None:
        """Its name in ``languages`` ("de-DE", or several in order of preference, comma separated),
        else in another region's; ``None`` when it has none but the main name."""
        return name_in(self.translations, languages)

    def in_language(self, languages: str) -> ProductSummary:
        """This product with its name in ``languages``, else its main name."""
        name = self.translated_name(languages) or self.main_name or self.name
        return self if name == self.name else dataclasses.replace(self, name=name)


@dataclass
class ProductFacts:
    """Extra technical facts for a hardware program, beyond :class:`ProductSummary`."""

    mask_version: str | None
    is_secure: bool | None
    registration_number: str | None
    registration_date: datetime.date | None
    mediums: tuple[str, ...]


def product_facts(db: Session, program_id: str) -> ProductFacts | None:
    """The application mask version + KNX Secure flag and the hardware program's registration
    number/date and medium types, for ``program_id`` (a ``hardware2program_ref_id``)."""
    row = db.execute(
        select(
            Application.mask_version,
            Application.is_secure_enabled,
            HardwareProgram.registration_number,
            HardwareProgram.registration_date,
        )
        .select_from(HardwareProgram)
        .join(
            Application, Application.id == HardwareProgram.application_id, isouter=True
        )
        .where(HardwareProgram.id == program_id)
    ).first()
    if row is None:
        return None
    mediums = tuple(
        db.scalars(
            select(HardwareProgramMediumType.medium_type)
            .where(HardwareProgramMediumType.hardware_program_id == program_id)
            .order_by(HardwareProgramMediumType.medium_type)
        ).all()
    )
    return ProductFacts(row[0], row[1], row[2], row[3], mediums)


def _own[T](
    product: InstrumentedAttribute[T], hardware: InstrumentedAttribute[T]
) -> Case[T]:
    """A product's own value (``HardwareProduct``), else its hardware's (a catalog imported
    before the products' values were kept)."""
    return case((HardwareProduct.id.is_(None), hardware), else_=product)


def _list_products(
    db: Session, *conditions: ColumnElement[bool]
) -> list[ProductSummary]:
    """The products of the catalog items, joined to program/application/manufacturer, then those
    that came without one (from a project) but with their application program, or need none.
    Only those that meet ``conditions`` (on what :func:`_product_rows` joins)."""
    item, other = CatalogSectionProduct, UncatalogedProduct
    items = _product_rows(
        item.product_ref_id, item.hardware_program_id, item.name, item.id
    ).where(item.product_ref_id.is_not(None))
    uncataloged = _product_rows(
        other.product_ref_id,
        other.hardware_program_id,
        func.coalesce(other.name, Hardware.name),
        other.product_ref_id,
    ).where(
        # An older editor on the same catalog may have imported the item since.
        ~exists().where(
            item.product_ref_id == other.product_ref_id,
            item.hardware_program_id == other.hardware_program_id,
        ),
    )
    return _summaries(db, items.where(*conditions)) + [
        dataclasses.replace(product, has_catalog_item=False)
        for product in _summaries(db, uncataloged.where(*conditions))
    ]


def _product_rows(
    product_ref_id: InstrumentedAttribute[str] | InstrumentedAttribute[str | None],
    hardware_program_id: InstrumentedAttribute[str],
    name: ColumnElement[str | None] | InstrumentedAttribute[str | None],
    item_id: InstrumentedAttribute[str],
) -> Select[*tuple[Any, ...]]:
    """What :func:`_summaries` reads, for products of a table with these columns."""
    return (
        select(
            product_ref_id,
            hardware_program_id,
            name,
            _own(HardwareProduct.order_number, Hardware.order_number),
            HardwareProgram.application_id,
            Manufacturer.id,
            Manufacturer.name,
            Application.application_version,
            Hardware.name,
            Application.name,
            _own(HardwareProduct.is_rail_mounted, Hardware.is_rail_mounted),
            _own(HardwareProduct.width_mm, Hardware.width_mm),
            Hardware.bus_current,
            Hardware.is_power_supply,
            _ProductNames.names,
            _ItemNames.names,
        )
        .join(HardwareProgram, HardwareProgram.id == hardware_program_id)
        .join(Hardware, Hardware.id == HardwareProgram.hardware_id)
        .join(HardwareProduct, HardwareProduct.id == product_ref_id, isouter=True)
        .join(Manufacturer, Manufacturer.id == Hardware.manufacturer_id)
        .join(
            Application, Application.id == HardwareProgram.application_id, isouter=True
        )
        .join(_ProductNames, _ProductNames.ref_id == product_ref_id, isouter=True)
        .join(_ItemNames, _ItemNames.ref_id == item_id, isouter=True)
        .distinct()
    )


def _summaries(db: Session, rows: Select[*tuple[Any, ...]]) -> list[ProductSummary]:
    return [
        ProductSummary(
            product_ref_id=product_ref_id,
            hardware2program_ref_id=hardware_program_id,
            name=name,
            order_number=order_number,
            application_id=application_id,
            manufacturer_id=manufacturer_id,
            manufacturer_name=manufacturer_name,
            application_version=application_version,
            hardware_name=hardware_name,
            application_name=application_name,
            is_rail_mounted=is_rail_mounted,
            width_mm=width_mm,
            bus_current=bus_current,
            is_power_supply=is_power_supply,
            main_name=name,
            translations=names_of(product_names, item_names),
        )
        for (
            product_ref_id,
            hardware_program_id,
            name,
            order_number,
            application_id,
            manufacturer_id,
            manufacturer_name,
            application_version,
            hardware_name,
            application_name,
            is_rail_mounted,
            width_mm,
            bus_current,
            is_power_supply,
            product_names,
            item_names,
        ) in db.execute(rows)
    ]


def list_products(db: Session) -> list[ProductSummary]:
    """All products of the catalog: the catalog items with a ProductRefId, and the products a
    project brought without a catalog item, with their application program or needing none."""
    return _list_products(db)


def products_for_versions(
    db: Session, versions: Collection[tuple[str, str]]
) -> list[ProductSummary]:
    """The catalog's product versions among ``versions`` (pairs of product and hardware program,
    see :func:`~xknxeditor.catalog.core.archive_versions.archive_versions`), whichever file each
    is stored from. Lets an import list every version its file provides, also the ones the
    catalog has from another file, instead of reporting nothing. A version the catalog does not list
    (product data without ``Catalog.xml`` and without the application program it names) is taken
    from its hardware program, with the name the catalog keeps for its hardware and the product's
    own order number."""
    listed, unlisted = _products_for_versions(db, versions)
    return listed + unlisted


def _products_for_versions(
    db: Session, versions: Collection[tuple[str, str]]
) -> tuple[list[ProductSummary], list[ProductSummary]]:
    """:func:`products_for_versions`: those the catalog lists, and the others."""
    wanted = set(versions)
    listed = [
        product
        for product in _list_products(db)
        if (product.product_ref_id, product.hardware2program_ref_id) in wanted
    ]
    missing = wanted - {(p.product_ref_id, p.hardware2program_ref_id) for p in listed}
    return listed, _uncataloged_versions(db, missing)


@dataclass(frozen=True)
class KnownVersions:
    """What the catalog has of the product versions of a file before its import: those it lists,
    and those whose product and hardware program it has."""

    listed: frozenset[tuple[str, str]]
    complete: frozenset[tuple[str, str]]


def known_versions(db: Session, versions: Collection[tuple[str, str]]) -> KnownVersions:
    """What the catalog has of ``versions`` now, for :func:`imported_versions`."""
    wanted = set(versions)
    listed = {(p.product_ref_id, p.hardware2program_ref_id) for p in _list_products(db)}
    products = _present(db, HardwareProduct.id, {product for product, _ in wanted})
    programs = _present(db, HardwareProgram.id, {program for _, program in wanted})
    return KnownVersions(
        frozenset(wanted & listed),
        frozenset(v for v in wanted if v[0] in products and v[1] in programs),
    )


def _present(
    db: Session, column: InstrumentedAttribute[str], ids: Collection[str]
) -> set[str]:
    """Those of ``ids`` that ``column`` has."""
    ordered = sorted(ids)
    found: set[str] = set()
    # asked for in parts, well below SQLite's limit of parameters
    for start in range(0, len(ordered), 500):
        chunk = ordered[start : start + 500]
        found.update(db.scalars(select(column).where(column.in_(chunk))))
    return found


def imported_versions(
    db: Session, versions: Collection[tuple[str, str]], before: KnownVersions
) -> tuple[list[ProductSummary], frozenset[tuple[str, str]]]:
    """After the import of a file that provides ``versions``: :func:`products_for_versions`, and
    which of them are new since ``before``. New is one the catalog lists only now, even when it
    had the hardware program from the file of a variant (e.g. another color). One it does not list
    is new when it lacked the product or the hardware program."""
    listed, unlisted = _products_for_versions(db, versions)
    new = {(p.product_ref_id, p.hardware2program_ref_id) for p in listed}
    new -= before.listed
    new |= {
        (p.product_ref_id, p.hardware2program_ref_id) for p in unlisted
    } - before.complete
    return listed + unlisted, frozenset(new)


def _uncataloged_versions(
    db: Session, versions: set[tuple[str, str]]
) -> list[ProductSummary]:
    """The ``versions`` whose hardware program the catalog has, built from its hardware."""
    if not versions:
        return []
    programs = sorted({program for _product, program in versions})
    query = (
        select(
            HardwareProgram.id,
            Hardware.name,
            Hardware.order_number,
            HardwareProgram.application_id,
            Manufacturer.id,
            Manufacturer.name,
            Application.application_version,
            Application.name,
            Hardware.is_rail_mounted,
            Hardware.width_mm,
            Hardware.bus_current,
            Hardware.is_power_supply,
        )
        .join(Hardware, Hardware.id == HardwareProgram.hardware_id)
        .join(Manufacturer, Manufacturer.id == Hardware.manufacturer_id)
        .join(
            Application, Application.id == HardwareProgram.application_id, isouter=True
        )
    )
    # Per hardware program, the summary without its product.
    by_program: dict[str, ProductSummary] = {}
    # asked for in parts, well below SQLite's limit of parameters
    for start in range(0, len(programs), 500):
        chunk = programs[start : start + 500]
        for (
            program_id,
            hardware_name,
            order_number,
            application_id,
            manufacturer_id,
            manufacturer_name,
            application_version,
            application_name,
            is_rail_mounted,
            width_mm,
            bus_current,
            is_power_supply,
        ) in db.execute(query.where(HardwareProgram.id.in_(chunk))).all():
            by_program[program_id] = ProductSummary(
                product_ref_id="",
                hardware2program_ref_id=program_id,
                name=hardware_name,
                order_number=order_number,
                application_id=application_id,
                manufacturer_id=manufacturer_id,
                manufacturer_name=manufacturer_name,
                application_version=application_version,
                hardware_name=hardware_name,
                application_name=application_name,
                is_rail_mounted=is_rail_mounted,
                width_mm=width_mm,
                bus_current=bus_current,
                is_power_supply=is_power_supply,
                main_name=hardware_name,
                has_catalog_item=False,
            )
    products = sorted({product for product, _program in versions})
    own: dict[str, tuple[str | None, bool | None, float | None]] = {}
    names: dict[str, dict[str, str]] = {}
    for start in range(0, len(products), 500):
        chunk = products[start : start + 500]
        for product_id, order_number, is_rail_mounted, width_mm in db.execute(
            select(
                HardwareProduct.id,
                HardwareProduct.order_number,
                HardwareProduct.is_rail_mounted,
                HardwareProduct.width_mm,
            ).where(HardwareProduct.id.in_(chunk))
        ).all():
            own[product_id] = (order_number, is_rail_mounted, width_mm)
        for product_id, translated in db.execute(
            select(TranslatedName.ref_id, TranslatedName.names).where(
                TranslatedName.ref_id.in_(chunk)
            )
        ).all():
            names[product_id] = translated
    result: list[ProductSummary] = []
    for product_ref_id, program_id in sorted(versions):
        if program_id not in by_program:
            continue
        summary = dataclasses.replace(
            by_program[program_id],
            product_ref_id=product_ref_id,
            translations=names.get(product_ref_id, {}),
        )
        if product_ref_id in own:
            order_number, is_rail_mounted, width_mm = own[product_ref_id]
            summary = dataclasses.replace(
                summary,
                order_number=order_number,
                is_rail_mounted=is_rail_mounted,
                width_mm=width_mm,
            )
        result.append(summary)
    return result


def find_products_for_application(
    db: Session,
    *,
    manufacturer_id: str,
    application_number: int,
    application_version: int | None = None,
    mask_version: str | None = None,
) -> list[ProductSummary]:
    """Candidate products that run an application matching an id read off a device.

    A device only exposes its manufacturer, application number and application
    version (the 5-octet application program id), never a hardware/product ref.
    This resolves that triple back to the orderable products a project device can
    reference. When ``application_version`` is given only exact-version matches are
    returned; pass ``None`` to match on manufacturer and application number alone
    (useful when the installed version is no longer in the catalog).
    ``mask_version`` (e.g. ``"MV-0705"``) additionally constrains the mask version,
    so a product for a different device model is not offered.

    The products of the catalog items come first, then those a project brought without one, each
    product version once. One whose application program cannot be loaded, because the product file
    is gone, is left out.
    """
    conditions = [
        Manufacturer.id == manufacturer_id,
        Application.application_number == application_number,
    ]
    if application_version is not None:
        conditions.append(Application.application_version == application_version)
    if mask_version is not None:
        conditions.append(Application.mask_version == mask_version)
    products = _list_products(db, *conditions)
    available = {
        application_id
        for application_id in {product.application_id for product in products}
        if application_id is not None and has_application_file(db, application_id)
    }
    return [product for product in products if product.application_id in available]
