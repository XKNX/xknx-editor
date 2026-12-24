"""What the conversion of a product database left out: application programs and additional files
that could not be converted, and the products that lack their program."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class ProductWithoutProgram:
    """A product version whose application program was left out."""

    product_ref_id: str
    name: str
    order_number: str
    manufacturer_name: str
    # Its hardware program in the package; None when the package has no such version of the
    # product because of the missing program, so it is not imported.
    hardware2program_ref_id: str | None


@dataclass(frozen=True, slots=True)
class LeftOut:
    """An application program or additional file that is missing in the converted package."""

    kind: Literal["program", "file"]
    # The program's name and version, or the file with its folder.
    name: str
    reason: str
    products: tuple[ProductWithoutProgram, ...] = ()


def reason_text(error: Exception) -> str:
    """Why a part failed: the error's text, with its type where the text alone says too little
    (a ``KeyError`` is only its key)."""
    if type(error) in (ValueError, AssertionError) and str(error):
        return str(error)
    return f"{type(error).__name__}: {error}"
