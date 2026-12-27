from __future__ import annotations

from xknxeditor.catalog import ProductSummary

# pyright: reportPrivateUsage=false


def product(
    ref: str,
    manufacturer: str | None,
    name: str | None,
    order_number: str | None,
    version: int | None = 0x10,
) -> ProductSummary:
    return ProductSummary(
        product_ref_id=ref,
        hardware2program_ref_id=f"H-{ref}",
        name=name,
        order_number=order_number,
        application_id=None,
        manufacturer_id=f"M-{manufacturer or 'none'}",
        manufacturer_name=manufacturer,
        application_version=version,
    )


PRODUCTS = [
    product("P-1", "MDT technologies", "Dimming Controller 4-fold", "AKD-0424R.02"),
    product("P-2", "MDT technologies", "Switch Actuator 8-fold", "AKS-0816.03", 0x21),
    product("P-3", "Hager Electro", "Output module 4-fold", "TXA207C - a2"),
    product("P-4", "Berker", "Push\nbutton", "8014 01 60", 0x12),
    product("P-5", "Siemens", "Actuator", None),
    product("P-6", None, None, "5WG1 670", None),
]
