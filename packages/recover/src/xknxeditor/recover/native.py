"""Complete native read results that bypass catalog placeholder layouts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from xknxeditor.prod.parser_v2.encode import TypedPropertyKey

    from .read_config import RawGroupCommunication


@dataclass(frozen=True)
class ParameterReadResult:
    """Supplemental property tables used with a regular parameter memory image."""

    properties: dict[TypedPropertyKey, bytes]


@dataclass(frozen=True)
class NativeReadResult:
    """A provider's authoritative table read and retained reconstruction evidence.

    Parameter values belong to the native image, never to catalog placeholder
    references. Losses remain visible in the recovery result.
    """

    image: object
    communication: RawGroupCommunication
    losses: tuple[str, ...]
    snapshot: bytes | None = None
