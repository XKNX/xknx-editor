"""The devices whose product is not in the product data of an export."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from sqlalchemy.orm import Session

from xknxeditor.proj.core.control_characters import device_label
from xknxeditor.proj.core.manufacturer_xml import defined_products
from xknxeditor.proj.models import Device


@dataclass(frozen=True)
class MissingProduct:
    """A device whose product (its name and order number) an exported file does not have."""

    device_id: int
    # The individual address, when it has one, and the name of the device.
    device: str
    product_ref_id: str
    # As the project has them, "" for not known.
    product_name: str = ""
    order_number: str = ""

    def __str__(self) -> str:
        product = " ".join(filter(None, (self.product_name, self.order_number)))
        return f"{self.device or self.device_id} ({product or self.product_ref_id})"


def missing_products(
    session: Session, members: Mapping[str, bytes]
) -> list[MissingProduct]:
    """The devices whose product the manufacturer data ``members`` of an export does not declare."""
    known = defined_products(members)
    return [
        MissingProduct(
            device.id,
            device_label(device),
            product,
            device.product_name or "",
            device.order_number or "",
        )
        for device in session.query(Device).order_by(Device.id)
        if (product := device.product_ref_id) and product not in known
    ]
