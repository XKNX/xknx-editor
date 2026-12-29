"""ORM models for the catalog tables."""

import datetime

from sqlalchemy import JSON, Boolean, Date, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """Declarative base shared by all catalog tables."""


class Manufacturer(Base):
    """Manufacturer row, keyed by M-XXXX."""

    __tablename__ = "manufacturers"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str | None] = mapped_column(Text)

    hardware: Mapped[list["Hardware"]] = relationship(back_populates="manufacturer")


class Application(Base):
    """Application program referenced by hardware programs."""

    __tablename__ = "applications"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    application_number: Mapped[int | None] = mapped_column(Integer)
    application_version: Mapped[int | None] = mapped_column(Integer)
    mask_version: Mapped[str | None] = mapped_column(String)
    is_secure_enabled: Mapped[bool | None] = mapped_column(Boolean)

    programs: Mapped[list["HardwareProgram"]] = relationship(
        back_populates="application"
    )


class Hardware(Base):
    """Physical device from a manufacturer's Hardware.xml."""

    __tablename__ = "hardware"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    manufacturer_id: Mapped[str] = mapped_column(
        ForeignKey("manufacturers.id"), nullable=False, index=True
    )

    name: Mapped[str | None] = mapped_column(Text)
    order_number: Mapped[str | None] = mapped_column(Text, index=True)
    is_rail_mounted: Mapped[bool | None] = mapped_column(Boolean)
    width_mm: Mapped[float | None] = mapped_column(Float)
    description: Mapped[str | None] = mapped_column(Text)
    default_language: Mapped[str | None] = mapped_column(String)

    serial_number: Mapped[str | None] = mapped_column(String)
    version_number: Mapped[int | None] = mapped_column(Integer)
    bus_current: Mapped[float | None] = mapped_column(Float)
    has_application_program: Mapped[bool | None] = mapped_column(Boolean)
    is_coupler: Mapped[bool | None] = mapped_column(Boolean)
    is_power_supply: Mapped[bool | None] = mapped_column(Boolean)
    is_ip_enabled: Mapped[bool | None] = mapped_column(Boolean)
    no_download_without_plugin: Mapped[bool | None] = mapped_column(Boolean)

    manufacturer: Mapped["Manufacturer"] = relationship(back_populates="hardware")
    programs: Mapped[list["HardwareProgram"]] = relationship(back_populates="hardware")


class HardwareProduct(Base):
    """An orderable product of a hardware (``Hardware/Products/Product``), with what differs
    between the products of one hardware. ``Hardware`` keeps its first product's values for a
    catalog that has no row here (imported by an older version)."""

    __tablename__ = "hardware_products"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    hardware_id: Mapped[str] = mapped_column(
        ForeignKey("hardware.id"), nullable=False, index=True
    )
    order_number: Mapped[str | None] = mapped_column(Text)
    is_rail_mounted: Mapped[bool | None] = mapped_column(Boolean)
    width_mm: Mapped[float | None] = mapped_column(Float)


class HardwareProgram(Base):
    """Links a hardware item to its application program and source .knxprod."""

    __tablename__ = "hardware_programs"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    hardware_id: Mapped[str] = mapped_column(
        ForeignKey("hardware.id"), nullable=False, index=True
    )
    application_id: Mapped[str | None] = mapped_column(
        ForeignKey("applications.id"), index=True
    )
    # As stored by the import, maybe on another computer: read it through core.stored_files.
    knxprod_path: Mapped[str] = mapped_column(Text, nullable=False)

    registration_status: Mapped[str | None] = mapped_column(String)
    registration_number: Mapped[str | None] = mapped_column(String)
    registration_date: Mapped[datetime.date | None] = mapped_column(Date)

    hardware: Mapped["Hardware"] = relationship(back_populates="programs")
    application: Mapped["Application | None"] = relationship(back_populates="programs")
    medium_types: Mapped[list["HardwareProgramMediumType"]] = relationship(
        back_populates="hardware_program"
    )


class HardwareProgramMediumType(Base):
    """Medium type (TP/IP/RF) associated with a hardware program."""

    __tablename__ = "hardware_program_medium_types"

    hardware_program_id: Mapped[str] = mapped_column(
        ForeignKey("hardware_programs.id"), primary_key=True
    )
    medium_type: Mapped[str] = mapped_column(String, primary_key=True, index=True)

    hardware_program: Mapped["HardwareProgram"] = relationship(
        back_populates="medium_types"
    )


class HardwareProgramCouplerCapability(Base):
    """A coupler capability of a hardware program (``Hardware2Program@CouplerCapabilities``,
    e.g. ``SecurityProxy``)."""

    __tablename__ = "hardware_program_coupler_capabilities"

    hardware_program_id: Mapped[str] = mapped_column(
        ForeignKey("hardware_programs.id"), primary_key=True
    )
    capability: Mapped[str] = mapped_column(String, primary_key=True)


class CatalogSection(Base):
    """Hierarchical catalog section (self-referential parent/children)."""

    __tablename__ = "catalog_sections"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    manufacturer_id: Mapped[str] = mapped_column(String, index=True)
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("catalog_sections.id"), index=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    number: Mapped[str | None] = mapped_column(String)

    parent: Mapped["CatalogSection | None"] = relationship(
        back_populates="children", remote_side="CatalogSection.id"
    )
    children: Mapped[list["CatalogSection"]] = relationship(back_populates="parent")


class CatalogSectionProduct(Base):
    """Orderable product in a catalog section, binding a product_ref_id to a hardware program."""

    __tablename__ = "catalog_section_products"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    section_id: Mapped[str] = mapped_column(
        ForeignKey("catalog_sections.id"), nullable=False, index=True
    )
    hardware_program_id: Mapped[str] = mapped_column(
        ForeignKey("hardware_programs.id"), nullable=False, index=True
    )
    product_ref_id: Mapped[str | None] = mapped_column(String, index=True)
    name: Mapped[str | None] = mapped_column(Text)


class UncatalogedProduct(Base):
    """A product with a hardware program that came without a catalog item: from a project, whose
    product data has no ``Catalog.xml``. The catalog's list shows it next to the catalog items.

    Without foreign keys: an older editor on the same catalog does not know this table and could not
    delete a hardware program a row here refers to. A row whose program is gone is not listed."""

    __tablename__ = "uncataloged_products"

    product_ref_id: Mapped[str] = mapped_column(String, primary_key=True)
    hardware_program_id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True
    )
    name: Mapped[str | None] = mapped_column(Text)


class ProductFile(Base):
    """The product file that has a product with its catalog item for a hardware program. The
    variants of a hardware (e.g. its colors) share the program but can come in a file each, while
    ``HardwareProgram.knxprod_path`` names only the one its application is read from.

    Without foreign keys, as :class:`UncatalogedProduct`. An older editor does not write it: a
    product without a row, or whose file is gone, is looked for in the file of its program."""

    __tablename__ = "product_files"

    product_ref_id: Mapped[str] = mapped_column(String, primary_key=True)
    hardware_program_id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True
    )
    # Read it through core.stored_files, as HardwareProgram.knxprod_path.
    knxprod_path: Mapped[str] = mapped_column(Text, nullable=False)


class TranslatedName(Base):
    """The names of a product (``Product/@Text``) or of a catalog item (``CatalogItem/@Name``) in
    other languages than its own, by language identifier in lower case, in the order of the file.

    Without foreign keys, as :class:`UncatalogedProduct`: an older editor does not know it."""

    __tablename__ = "translated_names"

    ref_id: Mapped[str] = mapped_column(String, primary_key=True)
    names: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)


class CatalogMarker(Base):
    """A one-time change of the catalog that is done, by name (e.g. its store rewritten)."""

    __tablename__ = "catalog_markers"

    name: Mapped[str] = mapped_column(String, primary_key=True)
