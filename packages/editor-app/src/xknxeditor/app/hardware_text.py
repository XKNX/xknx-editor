"""Display texts for a product's hardware (DIN rail mounting, bus current)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.regional import regional_format
from xknxeditor.proj.core.bus_load import BusLoad, Hardware, shown_current

if TYPE_CHECKING:
    from xknxeditor.catalog import ProductSummary

# Width of one DIN rail module in millimetres.
_MODULE_WIDTH_MM = 18.0


def _number_text(value: float) -> str:
    """``value`` with at most one decimal, in the regional decimal format."""
    text = f"{value:.1f}".rstrip("0").rstrip(".")
    return text.replace(".", regional_format().decimal)


def rail_text(product: ProductSummary | None, yes: str, no: str) -> str:
    """``142.3 mm (8M)`` for a DIN rail device with a known width; ``-`` when unknown."""
    if product is None or product.is_rail_mounted is None:
        return "-"
    if not product.is_rail_mounted:
        return no
    width = product.width_mm
    if not width:
        return yes
    modules = max(1, round(width / _MODULE_WIDTH_MM))
    return f"{_number_text(width)} mm ({modules}M)"


def current_text(value: float | None, estimated: bool, estimated_label: str) -> str:
    """A bus current as shown, "10 mA", followed by ``estimated_label`` ("(estimated)") when
    it is an estimate; "-" for none."""
    if value is None or value <= 0:
        return "-"
    text = f"{_number_text(value)} mA"
    return f"{text} {estimated_label}" if estimated else text


def bus_load_text(load: BusLoad) -> str:
    """The bus current the devices of a segment need, beside the one its power supplies give:
    "185 mA of 640 mA"; without a power supply only the first."""
    needed = current_text(load.current, load.estimated, S.BUS_CURRENT_ESTIMATED)
    if not load.power_supplies:
        return needed
    if load.supplied is None:
        return S.BUS_CURRENT_SUPPLY_UNKNOWN.format(needed=needed)
    if load.current <= 0:
        needed = "0 mA"
    return S.BUS_CURRENT_OF_SUPPLY.format(
        needed=needed, supplied=current_text(load.supplied, False, "")
    )


def bus_current_text(product: ProductSummary | None, estimated_label: str) -> str:
    """A product's bus current: its hardware's, else the estimate for a device (that of a power
    supply for one), followed by ``estimated_label``; "-" for no product."""
    if product is None:
        return "-"
    value, estimated = shown_current(
        Hardware(product.bus_current, bool(product.is_power_supply)), estimate=True
    )
    return current_text(value, estimated, estimated_label)
