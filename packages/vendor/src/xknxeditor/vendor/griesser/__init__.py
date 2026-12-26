"""Griesser KNX actuators whose configuration picks a facade product and a motor per channel
(applications 6002, 6006 and 6109): the product sets the channel's positioning, motor and
product settings, the motor its motor settings. The choice itself is kept in two parameters
that are not downloaded: the product as ``<library>\\<product id>``, empty for the default
product, and the motor's id."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from .library import (
    LIBRARIES,
    MOTOR_PARAMETERS,
    MOTORS,
    PRODUCT_PARAMETERS,
    Library,
    Motor,
    Product,
)

__all__ = [
    "LIBRARIES",
    "MOTORS",
    "Choice",
    "Library",
    "Motor",
    "Product",
    "channels",
    "choice_of",
    "copied",
    "edits",
    "find_library",
    "find_motor",
    "find_product",
    "parameter",
    "product_key",
]

MANUFACTURER = "M-00EE"
PRODUCT = "PID_PROD_FASSADENPRODUKT"
MOTOR = "PID_PR_MOTORID"
DESCRIPTION = "PID_KANAL_BESCHREIBUNG"
DEFAULT_PRODUCT = ("GENERAL", 2052)
_CHANNEL = re.compile(rf"^{PRODUCT}#(\d+)$", re.ASCII)
_NUMBER = re.compile(r"\d+", re.ASCII)
_NAMES = (*PRODUCT_PARAMETERS, *MOTOR_PARAMETERS, PRODUCT, MOTOR)


def parameter(base: str, channel: int) -> str:
    """The name of the parameter ``base`` of ``channel`` (1-based)."""
    return f"{base}#{channel}"


def product_key(library: str, product: int) -> str:
    """The product parameter's value for ``product`` of ``library``."""
    return f"{library}\\{product}"


def find_library(key: str) -> Library | None:
    return next((lib for lib in LIBRARIES if lib.key == key), None)


def find_product(library: str, product: int) -> Product | None:
    found = find_library(library)
    if found is None:
        return None
    return next((p for p in found.products if p.id == product), None)


def find_motor(motor: int) -> Motor | None:
    return next((m for m in MOTORS if m.id == motor), None)


def channels(names: Iterable[str]) -> list[int]:
    """The channels (1-based) of an application with the parameter ``names`` that have every
    parameter of the choice; empty for another application."""
    found = set(names)
    numbers = sorted(
        int(match.group(1)) for name in found if (match := _CHANNEL.match(name))
    )
    return [n for n in numbers if all(parameter(b, n) in found for b in _NAMES)]


def _number(text: str) -> int | None:
    return int(text) if _NUMBER.fullmatch(text) else None


@dataclass(frozen=True)
class Choice:
    """A channel's choice as its parameters hold it. ``product`` is None for a product value
    no library has (``text``); ``product_changed`` / ``motor_changed``: a setting of the
    product / the motor shown for editing has another value than they give."""

    library: str
    product: Product | None
    text: str
    motor_id: int
    motor: Motor | None
    product_changed: bool
    motor_changed: bool


def choice_of(value: Callable[[str], str | None], channel: int) -> Choice:
    """The choice of ``channel``, read with ``value`` (a parameter's value by name)."""
    text = value(parameter(PRODUCT, channel)) or ""
    library, number = DEFAULT_PRODUCT
    if text:
        head, _, tail = text.partition("\\")
        found = _number(tail)
        library, number = head, -1 if found is None else found
    product = find_product(library, number)
    motor_id = _number(value(parameter(MOTOR, channel)) or "")
    motor_id = 0 if motor_id is None else motor_id
    motor = find_motor(motor_id)

    def differs(
        names: tuple[str, ...], values: tuple[int, ...], hidden: tuple[int, ...]
    ) -> bool:
        return any(
            (value(parameter(name, channel)) or "") != str(v)
            for i, (name, v) in enumerate(zip(names, values, strict=True))
            if i not in hidden
        )

    return Choice(
        library=library,
        product=product,
        text=text,
        motor_id=motor_id,
        motor=motor,
        product_changed=product is not None
        and differs(PRODUCT_PARAMETERS, product.values, product.hidden_settings),
        motor_changed=motor is not None
        and differs(MOTOR_PARAMETERS, motor.values, motor.hidden_settings),
    )


def edits(
    channel: int,
    motor: Motor,
    product: tuple[str, Product] | None = None,
) -> dict[str, str]:
    """The parameter values (by name) that give ``channel`` ``motor`` and, when given,
    ``product`` of its library: what the choice keeps and the settings they set."""
    found: dict[str, str] = {}
    if product is not None:
        library, chosen = product
        found[parameter(PRODUCT, channel)] = product_key(library, chosen.id)
        for name, v in zip(PRODUCT_PARAMETERS, chosen.values, strict=True):
            found[parameter(name, channel)] = str(v)
    found[parameter(MOTOR, channel)] = str(motor.id)
    for name, v in zip(MOTOR_PARAMETERS, motor.values, strict=True):
        found[parameter(name, channel)] = str(v)
    return found


def copied(
    value: Callable[[str], str | None], source: int, target: int
) -> dict[str, str]:
    """The parameter values (by name) that give ``target`` the product and motor of
    ``source`` with their settings as ``source`` has them."""
    return {
        parameter(name, target): value(parameter(name, source)) or "" for name in _NAMES
    }
