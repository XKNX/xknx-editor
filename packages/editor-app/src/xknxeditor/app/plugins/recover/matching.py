"""Rank catalog layouts against the application identity read from a device."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.catalog import ProductSummary
    from xknxeditor.prod.master import MasterData
    from xknxeditor.recover import AppId


@dataclass(frozen=True)
class OnlineVersion:
    catalog_item_id: str
    product_name: str
    order_number: str
    application_version: int


@dataclass(frozen=True)
class CatalogCandidate:
    product_ref_id: str
    hardware2program_ref_id: str
    application_id: str
    product_name: str
    mask_version: str
    application_version: int | None
    mediums: tuple[str, ...]
    match_reason: str
    hardware_name: str = ""
    order_number: str = ""
    manufacturer_name: str = ""

    @property
    def label(self) -> str:
        """Distinguish products and application variants in a compact picker."""
        order = f"{self.order_number} | " if self.order_number else ""
        return (
            f"{self.product_name} | {order}{self.application_id} | {self.mask_version} | "
            f"{self.hardware2program_ref_id}"
        )


def catalog_candidates(
    catalog: CatalogService,
    app_id: AppId,
    mask_id: str,
    master: MasterData | None,
    *,
    application_id: str | None = None,
) -> list[CatalogCandidate]:
    """Return every candidate in the best tier, with exact versions preceding mask matches.

    Compatibility is directional and requires an explicit master declaration. Hardware
    media must overlap the actual device mask's media whenever both are known. The products have
    their names in the product language, but are sorted by their own ones, so the first candidate
    and the indexes are the same in every language. Those of a catalog item come before those a
    project brought without one.
    """
    compatible = master.compatible_masks(mask_id) if master is not None else ()
    device_mediums = master.mask_mediums(mask_id) if master is not None else ()
    tiers: list[dict[tuple[str, str, str], tuple[CatalogCandidate, ProductSummary]]] = [
        {},
        {},
        {},
        {},
    ]
    for product in catalog.find_products_for_application(
        manufacturer_id=app_id.manufacturer_id,
        application_number=app_id.application_number,
    ):
        if product.application_id is None or (
            application_id is not None and product.application_id != application_id
        ):
            continue
        facts = catalog.product_facts(product.hardware2program_ref_id)
        if facts is None or facts.mask_version is None:
            continue
        mask = facts.mask_version
        if mask != mask_id and mask not in compatible:
            continue
        if (
            device_mediums
            and facts.mediums
            and not set(device_mediums).intersection(facts.mediums)
        ):
            continue
        version_differs = product.application_version != app_id.application_version
        mask_differs = mask != mask_id
        tier = 2 * version_differs + mask_differs
        reason = (
            "exact",
            "compatible_mask",
            "different_version",
            "different_version_compatible_mask",
        )[tier]
        key = (
            product.product_ref_id,
            product.hardware2program_ref_id,
            product.application_id,
        )
        candidate = CatalogCandidate(
            product.product_ref_id,
            product.hardware2program_ref_id,
            product.application_id,
            product.name or product.order_number or product.product_ref_id,
            mask,
            product.application_version,
            facts.mediums,
            reason,
            product.hardware_name or "",
            product.order_number or "",
            product.manufacturer_name or "",
        )
        tiers[tier][key] = candidate, product
    for candidates in tiers:
        if candidates:
            return [
                replace(
                    candidate,
                    product_name=catalog.product_name(product)
                    or candidate.product_name,
                )
                for candidate, product in sorted(
                    candidates.values(),
                    key=lambda item: (not item[1].has_catalog_item, item[0].label),
                )
            ]
    return []
