"""KNX hardware catalog backed by SQLite.

A pure-Python core (``core``) that works on any SQLAlchemy session, plus
:class:`CatalogService`, which owns the engine and the stored ``.knxprod`` files.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

_LAZY: dict[str, tuple[str, str]] = {
    "ApplicationSummary": (".core.applications", "ApplicationSummary"),
    "CatalogSectionNode": (".core.catalog_sections", "CatalogSectionNode"),
    "DifferingProgram": (".core.project_products", "DifferingProgram"),
    "ProductDeletion": (".core.delete", "ProductDeletion"),
    "CatalogService": (".core.service", "CatalogService"),
    "CatalogUnusableError": (".damage", "CatalogUnusableError"),
    "StoreTakenIn": (".core.service", "StoreTakenIn"),
    "take_damaged": (".damage", "take_damaged"),
    "HardwareFilters": (".core.hardware", "HardwareFilters"),
    "ProductFacts": (".core.products", "ProductFacts"),
    "ProductSummary": (".core.products", "ProductSummary"),
    "product_facts": (".core.products", "product_facts"),
    "ProgramSummary": (".core.hardware", "ProgramSummary"),
    "build_catalog_tree": (".core.catalog_sections", "build_catalog_tree"),
    "collect_section_ids": (".core.catalog_sections", "collect_section_ids"),
    "get_application_detail": (".core.applications", "get_application_detail"),
    "get_application_detail_by_id": (
        ".core.applications",
        "get_application_detail_by_id",
    ),
    "get_application_xml": (".core.applications", "get_application_xml"),
    "delete_product": (".core.delete", "delete_product"),
    "plan_product_deletion": (".core.delete", "plan_product_deletion"),
    "find_products_for_application": (
        ".core.products",
        "find_products_for_application",
    ),
    "get_hardware": (".core.hardware", "get_hardware"),
    "get_hardware_program": (".core.hardware", "get_hardware_program"),
    "get_manufacturer": (".core.manufacturers", "get_manufacturer"),
    "list_applications": (".core.applications", "list_applications"),
    "list_catalog_sections": (".core.catalog_sections", "list_catalog_sections"),
    "list_hardware": (".core.hardware", "list_hardware"),
    "list_manufacturers": (".core.manufacturers", "list_manufacturers"),
    "list_products": (".core.products", "list_products"),
    "products_for_versions": (".core.products", "products_for_versions"),
    "upload_knxprod": (".core.upload", "upload_knxprod"),
    "default_db_url": (".db", "default_db_url"),
    "knxprod_dir_for": (".db", "knxprod_dir_for"),
    "make_engine": (".db", "make_engine"),
}

__all__ = [
    "ApplicationSummary",
    "CatalogSectionNode",
    "CatalogService",
    "CatalogUnusableError",
    "DifferingProgram",
    "HardwareFilters",
    "ProductDeletion",
    "ProductFacts",
    "ProductSummary",
    "ProgramSummary",
    "StoreTakenIn",
    "build_catalog_tree",
    "collect_section_ids",
    "default_db_url",
    "delete_product",
    "find_products_for_application",
    "get_application_detail",
    "get_application_detail_by_id",
    "get_application_xml",
    "get_hardware",
    "get_hardware_program",
    "get_manufacturer",
    "knxprod_dir_for",
    "list_applications",
    "list_catalog_sections",
    "list_hardware",
    "list_manufacturers",
    "list_products",
    "make_engine",
    "plan_product_deletion",
    "product_facts",
    "products_for_versions",
    "take_damaged",
    "upload_knxprod",
]

if TYPE_CHECKING:
    from .core.applications import (
        ApplicationSummary,
        get_application_detail,
        get_application_detail_by_id,
        get_application_xml,
        list_applications,
    )
    from .core.catalog_sections import (
        CatalogSectionNode,
        build_catalog_tree,
        collect_section_ids,
        list_catalog_sections,
    )
    from .core.delete import ProductDeletion, delete_product, plan_product_deletion
    from .core.hardware import (
        HardwareFilters,
        ProgramSummary,
        get_hardware,
        get_hardware_program,
        list_hardware,
    )
    from .core.manufacturers import get_manufacturer, list_manufacturers
    from .core.products import (
        ProductFacts,
        ProductSummary,
        find_products_for_application,
        list_products,
        product_facts,
        products_for_versions,
    )
    from .core.project_products import DifferingProgram
    from .core.service import CatalogService, StoreTakenIn
    from .core.upload import upload_knxprod
    from .damage import CatalogUnusableError, take_damaged
    from .db import default_db_url, knxprod_dir_for, make_engine


def __getattr__(name: str) -> object:
    if name in _LAZY:
        import importlib

        module_path, attr = _LAZY[name]
        mod = importlib.import_module(module_path, __package__)
        value = getattr(mod, attr)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
