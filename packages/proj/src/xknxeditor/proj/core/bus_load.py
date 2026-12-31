"""How many devices a line or a segment has, the bus current they draw, and the one its power
supplies give.

A line counts the devices of all its segments; its bus current is that of its main segment, a
segment's that of its own devices. A device adds its hardware's bus current. A power supply
adds nothing, nor does a device without an individual address. A device whose hardware gives no
bus current (none, or 0) adds an estimated 10 mA, and the total is then estimated. A device on
an IoT segment, or one that is not a coupler on a line whose main segment is RF, needs no
estimate and adds nothing.

A power supply feeds its own segment only, with or without an individual address, and several add
up. In product data its bus current is what it gives, but sometimes the little it needs itself:
one without a value, or with less than 100 mA, makes what the segment gets unknown.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass

from xknxeditor.proj.core.medium import MEDIUM_IOT, MEDIUM_RF

# The bus current a device without data is estimated to draw, and the one a power supply
# without data is shown with, in mA.
ESTIMATED_DEVICE_CURRENT = 10.0
ESTIMATED_POWER_SUPPLY_CURRENT = 320.0
# A power supply whose data says less than this (mA) tells its own need, not what it gives.
MIN_POWER_SUPPLY_CURRENT = 100.0


@dataclass(frozen=True)
class Hardware:
    """What the catalog tells about a device's hardware: its bus current (mA, None or 0 for
    none), whether it is a power supply, and whether it is a coupler."""

    bus_current: float | None = None
    power_supply: bool = False
    coupler: bool = False


@dataclass(frozen=True)
class BusLoad:
    """The devices of a line or a segment and the bus current they draw (mA); ``estimated``
    when a device without data added the estimate, ``known`` the part of it from product data.
    ``power_supplies`` is the number of its power supplies, ``supplied`` what they give together
    (mA), None without one or when it is unknown."""

    devices: int = 0
    current: float = 0.0
    estimated: bool = False
    known: float = 0.0
    power_supplies: int = 0
    supplied: float | None = None

    @property
    def currents(self) -> BusCurrents:
        return BusCurrents(
            needed_ma=round(self.current, 1),
            known_ma=round(self.known, 1),
            supplied_ma=None if self.supplied is None else round(self.supplied, 1),
            power_supplies=self.power_supplies,
        )


@dataclass(frozen=True)
class BusCurrents:
    """The bus current of a segment as numbers (mA, one decimal as shown): what its devices need,
    the part of it from product data (without the estimates), what its power supplies give (None
    without one or when unknown), and how many of them there are."""

    needed_ma: float
    known_ma: float
    supplied_ma: float | None
    power_supplies: int

    @property
    def too_little(self) -> bool:
        """Whether the devices certainly need more than the power supplies give."""
        return self.supplied_ma is not None and self.known_ma > self.supplied_ma


def needs_estimate(
    hardware: Hardware | None, segment_medium: str, line_medium: str
) -> bool:
    """Whether a device without bus current data is estimated (see the module)."""
    if segment_medium == MEDIUM_IOT:
        return False
    coupler = hardware is not None and hardware.coupler
    return coupler or line_medium != MEDIUM_RF


def device_current(
    hardware: Hardware | None, *, has_address: bool, estimate: bool
) -> tuple[float, bool]:
    """What a device adds to its segment's bus current, and whether it is an estimate."""
    if hardware is not None and hardware.power_supply:
        return 0.0, False
    if not has_address:
        return 0.0, False
    if hardware is not None and hardware.bus_current:
        return hardware.bus_current, False
    if estimate:
        return ESTIMATED_DEVICE_CURRENT, True
    return 0.0, False


def shown_current(
    hardware: Hardware | None, *, estimate: bool
) -> tuple[float | None, bool]:
    """A device's own bus current as its details show it: its hardware's, else the estimate
    (that of a power supply for one) when it needs one, else None; and whether it is
    estimated."""
    if hardware is not None and hardware.bus_current:
        return hardware.bus_current, False
    if not estimate:
        return None, False
    if hardware is not None and hardware.power_supply:
        return ESTIMATED_POWER_SUPPLY_CURRENT, True
    return ESTIMATED_DEVICE_CURRENT, True


def supplied_current(supplies: Iterable[Hardware]) -> float | None:
    """What the power supplies give together; None without one or when one of them is unknown."""
    given = [supply.bus_current or 0.0 for supply in supplies]
    if not given or min(given) < MIN_POWER_SUPPLY_CURRENT:
        return None
    return sum(given)


def total(
    parts: Iterable[tuple[float, bool]],
    devices: int,
    supplies: Collection[Hardware] = (),
) -> BusLoad:
    """The load of ``devices`` devices whose bus currents are ``parts``, with the power
    ``supplies`` among them."""
    current = known = 0.0
    estimated = False
    for value, guess in parts:
        current += value
        if guess:
            estimated = True
        else:
            known += value
    return BusLoad(
        devices=devices,
        current=current,
        estimated=estimated,
        known=known,
        power_supplies=len(supplies),
        supplied=supplied_current(supplies),
    )
